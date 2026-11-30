# -*- coding: utf-8 -*-
"""core.quota.ledger — R-171 QUOTA-LEDGER (lane48, issue #197, Wave 9 v4.1+ §9.4).

SQLite-леджер использования cloud/local провайдеров: data/quota/ledger.db, таблица
usage(provider, model, window, used_tokens, used_requests, reset_at) — окна minute/day/week
(UTC; reset_at = конец текущего окна; при смене окна счётчики окна сбрасываются), плюс
cooldowns(provider, model, until_ts, reason, hits) для 429/Retry-After.

- запись из router/failover после каждого ответа (usage) и при 429/Retry-After (counter + cooldown);
- hard-stop дневного бюджета из settings.json (`quota.day_tokens` / `quota.day_requests`,
  опционально `quota.per_provider.<pid>.{day_tokens,day_requests}`) — router/matrix пропускает
  cloud-модель с why=ledger:* и переключается на local;
- reset — только с single-use confirmation token (TTL 15 мин, params-hash, core.plugins.confirmations);
- fail-closed (R-144): повреждённая БД → status UNAVAILABLE, read-only отдаёт UNAVAILABLE,
  mutating блокируется, агент не падает; отсутствующая запись НЕ блокирует запросы;
- схема — миграция через meta.schema_version (неизвестная версия > текущей → fail closed);
- в ledger только счётчики (provider/model/окно/числа) — никаких ключей (SEC-02), SSRF не применим
  (локальная БД); метрики quota.* в core/obs (OBS-01) с correlation IDs.

Модуль stdlib-only на import (sqlite3 — stdlib).
"""
import csv
import io
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

from core import obs

LEDGER_SCHEMA_VERSION = 1
LEDGER_OWNER = 'core/quota'

WINDOWS = ('minute', 'day', 'week')

DEFAULT_COOLDOWN_SEC = 60

CONFIRMATION_PLUGIN = 'core/quota'
CONFIRMATION_CAPABILITY = 'quota.reset'
CONFIRMATION_PERMISSION = 'write'
CONFIRMATION_POLICY = 'WRITE'

STATUS_OK = 'OK'
STATUS_UNAVAILABLE = 'UNAVAILABLE'

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS usage (
        provider TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        window TEXT NOT NULL,
        used_tokens INTEGER NOT NULL DEFAULT 0,
        used_requests INTEGER NOT NULL DEFAULT 0,
        reset_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (provider, model, window)
    )""",
    """CREATE TABLE IF NOT EXISTS cooldowns (
        provider TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        until_ts REAL NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        hits INTEGER NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL,
        PRIMARY KEY (provider, model)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_usage_updated ON usage(updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_usage_provider ON usage(provider)",
)


def _window_bounds(window, now):
    """(period_key, reset_at_epoch) для окна minute/day/week в UTC. reset_at — конец текущего периода."""
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    if window == 'minute':
        start = dt.replace(second=0, microsecond=0)
        end = start + timedelta(minutes=1)
    elif window == 'day':
        start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif window == 'week':
        iso = dt.isocalendar()
        start = datetime.fromisocalendar(iso[0], iso[1], 1).replace(tzinfo=timezone.utc)
        end = start + timedelta(weeks=1)
    else:
        raise ValueError('unknown window: %r' % (window,))
    return start.strftime('%Y-%m-%dT%H:%M:%SZ') if window == 'minute' else (
        start.strftime('%Y-%m-%d') if window == 'day' else start.strftime('%G-W%V')), end.timestamp()


def _iso(ts):
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError, OSError):
        return ''


def _int_or_none(v):
    try:
        if v is None:
            return None
        return int(v)
    except (TypeError, ValueError):
        return None


class QuotaLedger:
    """SQLite-леджер квот. Fail-closed на corrupt БД; missing rows = zeros (не блокируют)."""

    def __init__(self, data_dir, settings_path=None, limits=None, now_fn=None, confirmations=None):
        self.data_dir = os.path.abspath(data_dir)
        os.makedirs(self.data_dir, exist_ok=True)
        self.db_path = os.path.join(self.data_dir, 'ledger.db')
        self.confirmations_path = os.path.join(self.data_dir, 'confirmations.json')
        base = os.path.dirname(os.path.dirname(self.data_dir))
        self.settings_path = settings_path or os.path.join(base, 'settings.json')
        self._limits = limits
        self._now = now_fn or time.time
        self._confirmations = confirmations
        self._lock = threading.RLock()
        self._conn = None
        self._status = STATUS_OK
        self._error = ''
        self._limits_mtime = None
        self._limits_cache = None
        # in-memory view (hot path router/matrix, без I/O): day-агрегат per provider + cooldowns.
        # Прогревается один раз из БД (_warm_view), далее обновляется синхронно при record_*/reset.
        self._view_loaded = False
        self._day_view = {}
        self._cd_view = {}
        try:
            self._db()
            self._warm_view()
            self._status = STATUS_OK
            self._error = ''
        except sqlite3.Error as e:
            self._fail(e)

    # ---------------------------------------------------------- db / schema

    def _db(self):
        """Connection + schema init + schema_version check (миграция, fail closed на unknown)."""
        if self._conn is not None:
            return self._conn
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA busy_timeout=3000')
            for stmt in _SCHEMA:
                conn.execute(stmt)
            row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is None:
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                             (str(LEDGER_SCHEMA_VERSION),))
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('owner', ?)", (LEDGER_OWNER,))
                conn.commit()
            else:
                try:
                    version = int(row['value'])
                except (TypeError, ValueError):
                    version = -1
                if version > LEDGER_SCHEMA_VERSION:
                    raise sqlite3.DatabaseError(
                        'unknown schema_version %r (expected <= %r) — fail closed, no downgrade' % (version, LEDGER_SCHEMA_VERSION))
                # миграции: v1 — единственная; цикл на будущее (R-145)
                while version < LEDGER_SCHEMA_VERSION:
                    version += 1
                    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(version),))
                conn.commit()
        except sqlite3.Error:
            try:
                conn.close()
            except Exception:
                pass
            raise
        self._conn = conn
        return conn

    def _fail(self, err):
        """Fail-closed: corrupt/unknown-schema БД → UNAVAILABLE (read-only отдаёт UNAVAILABLE, mutating блокируется)."""
        self._status = STATUS_UNAVAILABLE
        self._error = '%s: %s' % (type(err).__name__, str(err)[:200])
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
        try:
            obs.inc('quota.ledger.unavailable')
            obs.emit('quota.ledger.unavailable', 'quota ledger UNAVAILABLE (fail-closed): %s' % self._error, level='error')
        except Exception:
            pass

    def status(self):
        with self._lock:
            return {'status': self._status, 'error': self._error, 'db': self.db_path,
                    'schema_version': LEDGER_SCHEMA_VERSION, 'owner': LEDGER_OWNER}

    # ---------------------------------------------------------- in-memory view (hot path, без I/O)

    def _warm_view(self):
        """Однократный прогрев view из БД (2 запроса): day-агрегат per provider + активные cooldowns."""
        with self._lock:
            if self._view_loaded:
                return
            conn = self._db()
            now = self._now()
            day_key = _window_bounds('day', now)[0]
            day = {}
            for r in conn.execute(
                    "SELECT provider, SUM(used_tokens) AS t, SUM(used_requests) AS r FROM usage "
                    "WHERE window='day' AND reset_at > ? GROUP BY provider", (now,)).fetchall():
                day[str(r['provider'])] = {'used_tokens_day': int(r['t'] or 0), 'used_requests_day': int(r['r'] or 0),
                                            'day_key': day_key}
            cd = {}
            for r in conn.execute(
                    "SELECT provider, model, MAX(until_ts) AS u FROM cooldowns WHERE until_ts > ? GROUP BY provider, model",
                    (now,)).fetchall():
                cd[(str(r['provider']), str(r['model']))] = float(r['u'])
            self._day_view = day
            self._cd_view = cd
            self._view_loaded = True

    def _view_day(self, pid, now):
        dv = self._day_view.get(pid)
        day_key = _window_bounds('day', now)[0]
        if dv is None or dv.get('day_key') != day_key:
            return {'used_tokens_day': 0, 'used_requests_day': 0, 'day_key': day_key}
        return dv

    def _view_cooldown_until(self, pid, model, now):
        best = None
        for (p, m), until in self._cd_view.items():
            if p != pid or until <= now:
                continue
            if model is not None and m != str(model or ''):
                continue
            if best is None or until > best:
                best = until
        return best

    def _view_hard_stop(self, pid, now):
        """hard-stop из in-memory view + limits (без I/O)."""
        dv = self._view_day(pid, now)
        used_t = int(dv['used_tokens_day'])
        used_r = int(dv['used_requests_day'])
        lim = self._provider_limits(pid)
        dt = lim.get('day_tokens')
        dr = lim.get('day_requests')
        hard = False
        reason = ''
        if dt is not None and used_t >= int(dt):
            hard = True
            reason = 'day_tokens_exhausted'
        elif dr is not None and used_r >= int(dr):
            hard = True
            reason = 'day_requests_exhausted'
        cd = self._view_cooldown_until(pid, None, now)
        return {'provider': pid,
                'used_tokens_day': used_t, 'used_requests_day': used_r,
                'day_tokens_limit': dt, 'day_requests_limit': dr,
                'remaining_day_tokens': None if dt is None else max(0, int(dt) - used_t),
                'remaining_day_requests': None if dr is None else max(0, int(dr) - used_r),
                'hard_stopped': hard, 'reason': reason,
                'cooldown_until': cd, 'cooldown_active': cd is not None}

    # ---------------------------------------------------------- limits (settings.json)

    def limits(self):
        """Дневной бюджет из settings.json: quota.day_tokens/day_requests + quota.per_provider.<pid>.

        Кэш по mtime; injected `limits` (тесты) имеет приоритет. None — лимита нет (fail-open)."""
        if self._limits is not None:
            return self._limits
        path = self.settings_path
        try:
            mt = os.path.getmtime(path)
        except OSError:
            return {'day_tokens': None, 'day_requests': None, 'per_provider': {}}
        with self._lock:
            if self._limits_cache is not None and self._limits_mtime == mt:
                return self._limits_cache
        try:
            with open(path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
        q = cfg.get('quota') if isinstance(cfg, dict) and isinstance(cfg.get('quota'), dict) else {}
        per_provider = {}
        pp = q.get('per_provider')
        if isinstance(pp, dict):
            for pid, v in pp.items():
                if isinstance(v, dict):
                    per_provider[str(pid)] = {'day_tokens': _int_or_none(v.get('day_tokens')),
                                              'day_requests': _int_or_none(v.get('day_requests'))}
        out = {'day_tokens': _int_or_none(q.get('day_tokens', cfg.get('quota_day_tokens') if isinstance(cfg, dict) else None)),
               'day_requests': _int_or_none(q.get('day_requests', cfg.get('quota_day_requests') if isinstance(cfg, dict) else None)),
               'per_provider': per_provider}
        with self._lock:
            self._limits_cache = out
            self._limits_mtime = mt
        return out

    def _provider_limits(self, provider):
        lim = self.limits()
        pid = str(provider or '')
        pp = lim.get('per_provider') or {}
        own = pp.get(pid) or {}
        return {
            'day_tokens': own.get('day_tokens') if own.get('day_tokens') is not None else lim.get('day_tokens'),
            'day_requests': own.get('day_requests') if own.get('day_requests') is not None else lim.get('day_requests'),
        }

    # ---------------------------------------------------------- record (mutating state, но fail-open для агента)

    def record_usage(self, provider, model='', tokens=0, requests=1, now=None, correlation_id=''):
        """Запись usage после ответа: upsert всех окон minute/day/week (сброс при смене окна).

        Никогда не бросает: corrupt БД → {'ok': False, 'status': 'UNAVAILABLE'} (агент не падает)."""
        now = self._now() if now is None else float(now)
        pid = str(provider or '')
        model = str(model or '')
        tokens = max(0, int(tokens or 0))
        requests = max(0, int(requests or 0))
        try:
            with self._lock:
                conn = self._db()
                windows = {}
                with conn:
                    for w in WINDOWS:
                        _key, reset_at = _window_bounds(w, now)
                        row = conn.execute(
                            'SELECT used_tokens, used_requests, reset_at FROM usage WHERE provider=? AND model=? AND window=?',
                            (pid, model, w)).fetchone()
                        if row is not None and float(row['reset_at']) > now:
                            nt = int(row['used_tokens']) + tokens
                            nr = int(row['used_requests']) + requests
                        else:
                            nt, nr = tokens, requests
                        conn.execute(
                            'INSERT INTO usage(provider, model, window, used_tokens, used_requests, reset_at, updated_at) '
                            'VALUES (?,?,?,?,?,?,?) ON CONFLICT(provider, model, window) DO UPDATE SET '
                            'used_tokens=excluded.used_tokens, used_requests=excluded.used_requests, '
                            'reset_at=excluded.reset_at, updated_at=excluded.updated_at',
                            (pid, model, w, nt, nr, reset_at, now))
                        windows[w] = {'used_tokens': nt, 'used_requests': nr, 'reset_at': reset_at}
                day_key = _window_bounds('day', now)[0]
                dv = self._day_view.get(pid)
                if dv is None or dv.get('day_key') != day_key:
                    self._day_view[pid] = {'used_tokens_day': tokens, 'used_requests_day': requests, 'day_key': day_key}
                else:
                    dv['used_tokens_day'] = int(dv['used_tokens_day']) + tokens
                    dv['used_requests_day'] = int(dv['used_requests_day']) + requests
                self._view_loaded = True
                self._status = STATUS_OK
                self._error = ''
        except sqlite3.Error as e:
            self._fail(e)
            return {'ok': False, 'status': STATUS_UNAVAILABLE, 'error': self._error,
                    'provider': pid, 'model': model, 'tokens': tokens, 'requests': requests}
        except Exception as e:
            self._fail(e)
            return {'ok': False, 'status': STATUS_UNAVAILABLE, 'error': self._error,
                    'provider': pid, 'model': model, 'tokens': tokens, 'requests': requests}
        hard = self._view_hard_stop(pid, now)
        try:
            obs.inc('quota.ledger.usage', provider=pid)
            obs.gauge('quota.ledger.day_tokens.%s' % pid, hard['used_tokens_day'])
            obs.gauge('quota.ledger.day_requests.%s' % pid, hard['used_requests_day'])
            if hard['hard_stopped']:
                obs.inc('quota.ledger.hard_stop', provider=pid, reason=hard['reason'])
                obs.emit('quota.ledger.hard_stop', 'day-limit hard-stop %s: %s (used_tokens_day=%d used_requests_day=%d)' % (
                    pid, hard['reason'], hard['used_tokens_day'], hard['used_requests_day']),
                    level='warning', correlation_id=correlation_id or None, provider=pid, reason=hard['reason'])
            obs.emit('quota.ledger.usage', 'usage %s/%s tokens=%d requests=%d day=%d/%s' % (
                pid, model, tokens, requests, hard['used_tokens_day'],
                'None' if hard['day_tokens_limit'] is None else hard['day_tokens_limit']),
                level='info', correlation_id=correlation_id or None, provider=pid, model=model,
                tokens=tokens, requests=requests, used_tokens_day=hard['used_tokens_day'])
        except Exception:
            pass
        return {'ok': True, 'status': STATUS_OK, 'provider': pid, 'model': model,
                'tokens': tokens, 'requests': requests, 'windows': windows}

    def record_rate_limit(self, provider, model='', retry_after_sec=None, reason='quota_429', now=None, correlation_id=''):
        """429/Retry-After → счётчик + cooldown (cooldowns.hits+1, until_ts = now + retry_after|60с)."""
        now = self._now() if now is None else float(now)
        pid = str(provider or '')
        model = str(model or '')
        ra = _int_or_none(retry_after_sec)
        cooldown_sec = max(1, ra) if ra is not None and ra > 0 else DEFAULT_COOLDOWN_SEC
        until_ts = now + cooldown_sec
        reason = str(reason or 'quota_429')[:60]
        try:
            with self._lock:
                conn = self._db()
                with conn:
                    row = conn.execute('SELECT hits FROM cooldowns WHERE provider=? AND model=?', (pid, model)).fetchone()
                    hits = (int(row['hits']) + 1) if row is not None else 1
                    conn.execute(
                        'INSERT INTO cooldowns(provider, model, until_ts, reason, hits, updated_at) VALUES (?,?,?,?,?,?) '
                        'ON CONFLICT(provider, model) DO UPDATE SET until_ts=excluded.until_ts, reason=excluded.reason, '
                        'hits=excluded.hits, updated_at=excluded.updated_at',
                        (pid, model, until_ts, reason, hits, now))
                self._cd_view[(pid, model)] = until_ts
                self._view_loaded = True
                self._status = STATUS_OK
                self._error = ''
        except Exception as e:
            self._fail(e)
            return {'ok': False, 'status': STATUS_UNAVAILABLE, 'error': self._error,
                    'provider': pid, 'model': model, 'cooldown_until': None}
        try:
            obs.inc('quota.ledger.rate_limit', provider=pid, reason=reason)
            obs.gauge('quota.ledger.cooldown_until.%s' % pid, until_ts)
            obs.emit('quota.ledger.rate_limit', '429/rate-limit %s/%s: cooldown %ds (until %s), hits=%d, retry_after=%s' % (
                pid, model, cooldown_sec, _iso(until_ts), hits, ra),
                level='warning', correlation_id=correlation_id or None, provider=pid, model=model,
                retry_after_sec=ra, cooldown_sec=cooldown_sec, hits=hits)
        except Exception:
            pass
        return {'ok': True, 'status': STATUS_OK, 'provider': pid, 'model': model,
                'retry_after_sec': ra, 'cooldown_sec': cooldown_sec, 'cooldown_until': until_ts, 'hits': hits}

    # ---------------------------------------------------------- read views

    def _current_rows(self, conn, provider=None, model=None):
        """Текущие (не expired) строки usage: reset_at > now. Отсутствие записи = zeros."""
        now = self._now()
        sql = 'SELECT provider, model, window, used_tokens, used_requests, reset_at, updated_at FROM usage WHERE reset_at > ?'
        args = [now]
        if provider:
            sql += ' AND provider=?'
            args.append(str(provider))
        if model:
            sql += ' AND model=?'
            args.append(str(model))
        sql += ' ORDER BY provider, model, window'
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    def _cooldown_rows(self, conn, provider=None, model=None):
        sql = 'SELECT provider, model, until_ts, reason, hits, updated_at FROM cooldowns'
        args = []
        if provider:
            sql += ' WHERE provider=?'
            args.append(str(provider))
            if model:
                sql += ' AND model=?'
                args.append(str(model))
        sql += ' ORDER BY updated_at DESC'
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    def _hard_stop_view(self, provider, now=None):
        """Агрегат day-окна по провайдеру + hard-stop по дневному бюджету из settings (fail-open: нет лимита/записи → False)."""
        now = self._now() if now is None else float(now)
        pid = str(provider or '')
        used_t = 0
        used_r = 0
        try:
            with self._lock:
                conn = self._db()
                rows = conn.execute(
                    "SELECT used_tokens, used_requests FROM usage WHERE provider=? AND window='day' AND reset_at > ?",
                    (pid, now)).fetchall()
            used_t = sum(int(r['used_tokens']) for r in rows)
            used_r = sum(int(r['used_requests']) for r in rows)
        except Exception:
            pass
        lim = self._provider_limits(pid)
        dt = lim.get('day_tokens')
        dr = lim.get('day_requests')
        hard = False
        reason = ''
        if dt is not None and used_t >= int(dt):
            hard = True
            reason = 'day_tokens_exhausted'
        elif dr is not None and used_r >= int(dr):
            hard = True
            reason = 'day_requests_exhausted'
        cooldown_until = None
        try:
            with self._lock:
                conn = self._db()
                row = conn.execute(
                    'SELECT until_ts FROM cooldowns WHERE provider=? AND until_ts > ? ORDER BY until_ts DESC LIMIT 1',
                    (pid, now)).fetchone()
            if row is not None:
                cooldown_until = float(row['until_ts'])
        except Exception:
            pass
        return {'provider': pid,
                'used_tokens_day': used_t, 'used_requests_day': used_r,
                'day_tokens_limit': dt, 'day_requests_limit': dr,
                'remaining_day_tokens': None if dt is None else max(0, int(dt) - used_t),
                'remaining_day_requests': None if dr is None else max(0, int(dr) - used_r),
                'hard_stopped': hard, 'reason': reason,
                'cooldown_until': cooldown_until, 'cooldown_active': cooldown_until is not None}

    def check(self, provider, model=None, now=None):
        """Read-view для router/matrix: in-memory (hot path, без I/O после прогрева) + cooldown + hard-stop.

        UNAVAILABLE при corrupt БД (fail-closed для read-only REST; matrix тогда fail-open — не блокирует).
        Отсутствие записи НЕ блокирует (zeros, hard_stopped=False)."""
        now = self._now() if now is None else float(now)
        pid = str(provider or '')
        mdl = str(model) if model else None
        with self._lock:
            if self._status != STATUS_OK:
                return {'status': STATUS_UNAVAILABLE, 'error': self._error, 'provider': pid, 'model': mdl or '',
                        'hard_stopped': False, 'reason': '', 'cooldown_active': False, 'cooldown_until': None,
                        'used_tokens_day': 0, 'used_requests_day': 0, 'windows': {}}
            if not self._view_loaded:
                try:
                    self._warm_view()
                except Exception as e:
                    self._fail(e)
                    return {'status': STATUS_UNAVAILABLE, 'error': self._error, 'provider': pid, 'model': mdl or '',
                            'hard_stopped': False, 'reason': '', 'cooldown_active': False, 'cooldown_until': None,
                            'used_tokens_day': 0, 'used_requests_day': 0, 'windows': {}}
            hard = self._view_hard_stop(pid, now)
            cd_until = self._view_cooldown_until(pid, mdl, now)
        return {'status': STATUS_OK, 'provider': pid, 'model': mdl or '',
                'windows': {'day': {'used_tokens': hard['used_tokens_day'], 'used_requests': hard['used_requests_day'],
                                    'reset_at': _window_bounds('day', now)[1]}},
                'used_tokens_day': hard['used_tokens_day'], 'used_requests_day': hard['used_requests_day'],
                'day_tokens_limit': hard['day_tokens_limit'], 'day_requests_limit': hard['day_requests_limit'],
                'remaining_day_tokens': hard['remaining_day_tokens'],
                'hard_stopped': hard['hard_stopped'], 'reason': hard['reason'],
                'cooldown_active': cd_until is not None, 'cooldown_until': cd_until}

    def summary(self, provider=None, now=None):
        """Read-only summary: entries per (provider, model) по текущим окнам + cooldowns + per-provider hard-stop."""
        now = self._now() if now is None else float(now)
        try:
            with self._lock:
                conn = self._db()
                rows = self._current_rows(conn, provider=provider)
                cooldowns = self._cooldown_rows(conn, provider=provider)
                self._status = STATUS_OK
                self._error = ''
        except Exception as e:
            self._fail(e)
            return {'status': STATUS_UNAVAILABLE, 'error': self._error, 'generated_at': _iso(now),
                    'limits': self.limits(), 'entries': [], 'providers': [], 'cooldowns': []}
        entries_map = {}
        for r in rows:
            key = (r['provider'], r['model'])
            e = entries_map.setdefault(key, {'provider': r['provider'], 'model': r['model'], 'windows': {},
                                             'cooldown_until': None, 'cooldown_active': False, 'cooldown_reason': ''})
            e['windows'][r['window']] = {'used_tokens': int(r['used_tokens']), 'used_requests': int(r['used_requests']),
                                         'reset_at': float(r['reset_at'])}
        for c in cooldowns:
            key = (c['provider'], c['model'])
            e = entries_map.setdefault(key, {'provider': c['provider'], 'model': c['model'], 'windows': {},
                                             'cooldown_until': None, 'cooldown_active': False, 'cooldown_reason': ''})
            until = float(c['until_ts'])
            if e['cooldown_until'] is None or until > e['cooldown_until']:
                e['cooldown_until'] = until
                e['cooldown_reason'] = str(c['reason'])
            e['cooldown_active'] = e['cooldown_until'] is not None and e['cooldown_until'] > now
        providers = []
        pids = sorted({r['provider'] for r in rows} | {c['provider'] for c in cooldowns})
        if provider:
            pids = [p for p in pids if p == str(provider)]
        for pid in pids:
            providers.append(self._hard_stop_view(pid, now))
        entries = sorted(entries_map.values(), key=lambda e: (e['provider'], e['model']))
        return {'status': STATUS_OK, 'generated_at': _iso(now), 'limits': self.limits(),
                'entries': entries, 'providers': providers,
                'cooldowns': [c for c in cooldowns]}

    def ledger_rows(self, limit=200, provider=None, window=None, current_only=False):
        """Read-only: сырые строки usage (+ cooldowns). UNAVAILABLE при corrupt БД — без exception."""
        try:
            limit = max(1, min(int(limit), 5000))
        except (TypeError, ValueError):
            limit = 200
        try:
            with self._lock:
                conn = self._db()
                sql = 'SELECT provider, model, window, used_tokens, used_requests, reset_at, updated_at FROM usage'
                args = []
                conds = []
                if provider:
                    conds.append('provider=?')
                    args.append(str(provider))
                if window:
                    conds.append('window=?')
                    args.append(str(window))
                if current_only:
                    conds.append('reset_at > ?')
                    args.append(self._now())
                if conds:
                    sql += ' WHERE ' + ' AND '.join(conds)
                sql += ' ORDER BY updated_at DESC LIMIT ?'
                args.append(limit)
                rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
                cooldowns = self._cooldown_rows(conn, provider=provider)
                self._status = STATUS_OK
                self._error = ''
        except Exception as e:
            self._fail(e)
            return {'status': STATUS_UNAVAILABLE, 'error': self._error, 'rows': [], 'cooldowns': [], 'count': 0}
        return {'status': STATUS_OK, 'rows': rows, 'cooldowns': cooldowns, 'count': len(rows)}

    # ---------------------------------------------------------- reset (mutating — только с confirmation token)

    def reset(self, provider=None, model=None, now=None):
        """Сброс ledger (usage/cooldowns). Fail-closed: UNAVAILABLE → {'ok': False, 'blocked': True}."""
        now = self._now() if now is None else float(now)
        pid = str(provider) if provider else None
        mdl = str(model) if model else None
        try:
            with self._lock:
                conn = self._db()
                with conn:
                    if pid and mdl:
                        cu = conn.execute('DELETE FROM usage WHERE provider=? AND model=?', (pid, mdl)).rowcount
                        cc = conn.execute('DELETE FROM cooldowns WHERE provider=? AND model=?', (pid, mdl)).rowcount
                    elif pid:
                        cu = conn.execute('DELETE FROM usage WHERE provider=?', (pid,)).rowcount
                        cc = conn.execute('DELETE FROM cooldowns WHERE provider=?', (pid,)).rowcount
                    else:
                        cu = conn.execute('DELETE FROM usage').rowcount
                        cc = conn.execute('DELETE FROM cooldowns').rowcount
                if pid:
                    self._day_view.pop(pid, None)
                    self._cd_view = {k: v for k, v in self._cd_view.items() if k[0] != pid}
                else:
                    self._day_view = {}
                    self._cd_view = {}
                self._status = STATUS_OK
                self._error = ''
        except Exception as e:
            self._fail(e)
            return {'ok': False, 'blocked': True, 'status': STATUS_UNAVAILABLE, 'error': self._error,
                    'deleted_usage': 0, 'deleted_cooldowns': 0}
        try:
            obs.inc('quota.ledger.reset', provider=pid or 'all')
            obs.emit('quota.ledger.reset', 'quota ledger reset provider=%s model=%s (usage-%d, cooldowns-%d)' % (
                pid or 'all', mdl or 'all', cu, cc), level='warning', provider=pid or 'all')
        except Exception:
            pass
        return {'ok': True, 'status': STATUS_OK, 'provider': pid or 'all', 'model': mdl or 'all',
                'deleted_usage': cu, 'deleted_cooldowns': cc, 'at': now}

    # ---------------------------------------------------------- confirmation tokens (single-use, TTL 15 мин, params-hash)

    def _cm(self):
        if self._confirmations is None:
            from core.plugins.confirmations import ConfirmationManager
            self._confirmations = ConfirmationManager(path=self.confirmations_path, now=self._now)
        return self._confirmations

    @staticmethod
    def _reset_params(provider=None, model=None):
        return {'provider': str(provider or ''), 'model': str(model or '')}

    def create_reset_confirmation(self, provider=None, model=None):
        """POST /api/quota/reset без token → pending confirmation (single-use, TTL 15 мин, params-hash)."""
        params = self._reset_params(provider, model)
        item = self._cm().create(CONFIRMATION_PLUGIN, CONFIRMATION_CAPABILITY, params,
                                 CONFIRMATION_PERMISSION, CONFIRMATION_POLICY)
        try:
            obs.inc('quota.ledger.confirmation_required', provider=str(provider or 'all'))
            obs.emit('quota.ledger.confirmation_required', 'quota.reset confirmation required provider=%s model=%s (ttl=%ss)' % (
                provider or 'all', model or 'all', item.get('expires_in')), level='info',
                provider=str(provider or 'all'))
        except Exception:
            pass
        return item

    def consume_reset_confirmation(self, token, provider=None, model=None):
        """Проверка single-use token для reset; бросает core.plugins.confirmations.ConfirmationError
        (unknown/used/expired/params mismatch)."""
        params = self._reset_params(provider, model)
        item = self._cm().consume(str(token or ''), CONFIRMATION_PLUGIN, CONFIRMATION_CAPABILITY,
                                  CONFIRMATION_PERMISSION, CONFIRMATION_POLICY, params)
        try:
            obs.inc('quota.ledger.reset_confirmed', provider=str(provider or 'all'))
        except Exception:
            pass
        return item

    # ---------------------------------------------------------- CSV export (CLI)

    def to_csv(self, rows=None):
        """CSV-экспорт строк usage: provider,model,window,used_tokens,used_requests,reset_at,updated_at."""
        if rows is None:
            rows = self.ledger_rows(limit=5000)['rows']
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator='\n')
        w.writerow(['provider', 'model', 'window', 'used_tokens', 'used_requests', 'reset_at', 'updated_at'])
        for r in rows:
            w.writerow([r.get('provider', ''), r.get('model', ''), r.get('window', ''),
                        int(r.get('used_tokens', 0)), int(r.get('used_requests', 0)),
                        r.get('reset_at', ''), r.get('updated_at', '')])
        return buf.getvalue()
