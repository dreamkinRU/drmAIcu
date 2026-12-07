# -*- coding: utf-8 -*-
"""core.obs — OBS-01 (R-024): структурированные события и метрики.

In-memory ring buffer с retention (max событий + max возраст), correlation IDs
(contextvar + заголовок X-Correlation-ID), redaction через api.shared.redact_text
(SEC-02, lazy-import чтобы не было cycle: api -> routes_system -> core.obs),
метрики RAM/VRAM с честным «unsupported ≠ 0» (None вместо 0.0 на неподдерживаемой
платформе).

Модуль stdlib-only на уровне import; read-only эндпоинты — в api/routes_system.py
(/api/obs/events, /api/obs/metrics).

R-094 (lane21, issue #146): vibe_metrics() — метрики vibe-циклов поверх OBS-01 (read-only читает
core.vibe state: успех первой итерации, success rate, задержки run'ов, tokens/cost); snapshot_metrics()
отдаёт их в ключе 'vibe' (+ gauges/counters vibe.*), REST /api/obs/metrics подхватывает автоматически.
"""
import contextvars
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone

MAX_EVENTS = 1000
MAX_EVENT_AGE_SEC = 6 * 3600
MAX_RUNS = 100
MAX_COUNTERS = 500

_CID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')

_cid_var = contextvars.ContextVar('obs_correlation_id', default='')


_redact_text_fn = None  # lazy singleton: повторный import модуля на каждый emit — узкое место hot path


def _redact(value):
    """SEC-02 redaction через api.shared.redact_text (lazy, без cycle на import)."""
    global _redact_text_fn
    if _redact_text_fn is None:
        try:
            from api.shared import redact_text as _rt
            _redact_text_fn = _rt
        except Exception:
            _redact_text_fn = False
    if _redact_text_fn is False:
        return str(value or '')
    try:
        return _redact_text_fn(value)
    except Exception:
        return str(value or '')


def _redact_fields(fields):
    """Redaction по каждому значению отдельно (redact_text на JSON-дампе ломает кавычки)."""
    out = {}
    for k, v in (fields or {}).items():
        key = str(k)
        if isinstance(v, str):
            out[key] = '***' if _SECRET_KEY_RE.search(key) else _redact(v)
        elif isinstance(v, (int, float, bool)) or v is None:
            out[key] = v
        else:
            try:
                out[key] = json.loads(_redact(json.dumps(v, ensure_ascii=False, default=str)))
            except Exception:
                out[key] = _redact(str(v))
    return out


def new_correlation_id():
    return uuid.uuid4().hex[:16]


def bind_correlation_id(cid):
    _cid_var.set(str(cid or ''))
    return _cid_var.get()


def current_correlation_id():
    return _cid_var.get() or ''


def correlation_from_headers(headers):
    """X-Correlation-ID (валидный формат) или новый ID. headers — mapping-like."""
    try:
        raw = headers.get('x-correlation-id') or headers.get('X-Correlation-ID') or ''
    except AttributeError:
        raw = ''
    raw = str(raw).strip()
    if raw and _CID_RE.match(raw):
        return raw
    return new_correlation_id()


def correlation_from_request(request):
    return correlation_from_headers(getattr(request, 'headers', {}) or {})


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


class ObsStore:
    """Потокобезопасное хранилище событий/метрик с retention."""

    def __init__(self, max_events=MAX_EVENTS, max_age_sec=MAX_EVENT_AGE_SEC, max_runs=MAX_RUNS):
        self.max_events = int(max_events)
        self.max_age_sec = int(max_age_sec)
        self.max_runs = int(max_runs)
        self.started_at = time.time()
        self._events = deque(maxlen=self.max_events)
        self._runs = deque(maxlen=self.max_runs)
        self._counters = {}
        self._gauges = {}
        self._seq = 0
        self._lock = threading.RLock()

    def emit(self, kind, message='', level='info', correlation_id=None, **fields):
        """Структурированное событие: ts/seq/kind/level/correlation_id/message/fields (redacted)."""
        with self._lock:
            self._seq += 1
            ev = {
                'seq': self._seq,
                'ts': _ts_now(),
                'kind': str(kind or 'event'),
                'level': str(level or 'info'),
                'correlation_id': str(correlation_id or current_correlation_id() or ''),
                'message': _redact(message),
                'fields': _redact_fields(fields),
            }
            self._events.append(ev)
            self._prune_locked()
            return ev

    def _prune_locked(self):
        cutoff = time.time() - self.max_age_sec
        while self._events and _event_epoch(self._events[0]) < cutoff:
            self._events.popleft()

    def query(self, limit=200, kind=None, correlation_id=None, level=None, search=None):
        with self._lock:
            self._prune_locked()
            rows = list(self._events)
        if kind:
            rows = [r for r in rows if r['kind'] == kind]
        if correlation_id:
            rows = [r for r in rows if r.get('correlation_id') == correlation_id]
        if level:
            rows = [r for r in rows if r.get('level') == level]
        if search:
            needle = str(search).lower()
            rows = [r for r in rows if needle in (r.get('message') or '').lower()
                    or needle in (r.get('kind') or '').lower()
                    or needle in json.dumps(r.get('fields') or {}, ensure_ascii=False).lower()]
        try:
            limit = max(1, min(int(limit), self.max_events))
        except (TypeError, ValueError):
            limit = 200
        return rows[-limit:]

    def inc(self, name, amount=1, **labels):
        with self._lock:
            key = str(name)
            if labels:
                key = key + ':' + ','.join('%s=%s' % (k, labels[k]) for k in sorted(labels))
            if len(self._counters) >= MAX_COUNTERS and key not in self._counters:
                self._counters.clear()
            self._counters[key] = self._counters.get(key, 0) + int(amount)

    def gauge(self, name, value):
        with self._lock:
            self._gauges[str(name)] = value

    def record_run(self, entry):
        """Метрика запуска LLM (AI-02 TTFT / AI-03 provenance): история + counter + event."""
        with self._lock:
            run = dict(entry or {})
            run['ts'] = _ts_now()
            self._runs.append(run)
        self.inc('llm.runs')
        if entry.get('ttft_sec') is not None:
            self.gauge('llm.ttft_sec.last', entry.get('ttft_sec'))
        if entry.get('tps') is not None:
            self.gauge('llm.tps.last', entry.get('tps'))
        self.emit('llm.run', '%s %s/%s ttft=%ss tps=%s' % (
            entry.get('mode', '?'), entry.get('provider', '?'), entry.get('model', '?'),
            entry.get('ttft_sec'), entry.get('tps')),
            level='info', **{'run': _redact_fields(entry)})
        return run

    def runs(self, limit=20):
        with self._lock:
            rows = list(self._runs)
        try:
            limit = max(1, min(int(limit), self.max_runs))
        except (TypeError, ValueError):
            limit = 20
        return rows[-limit:]

    def snapshot_metrics(self):
        vibe = vibe_metrics()
        with self._lock:
            self._prune_locked()
            if vibe.get('available'):
                # R-094: vibe-счётчики/gauges поверх OBS-01 (аддитивно)
                for k in ('runs_total', 'runs_success', 'applied', 'escalations', 'cancelled', 'heal_retries'):
                    self._counters['vibe.' + k] = int(vibe.get(k) or 0)
                if vibe.get('first_iteration_success_rate') is not None:
                    self._gauges['vibe.first_iteration_success_rate'] = vibe['first_iteration_success_rate']
                if vibe.get('success_rate') is not None:
                    self._gauges['vibe.success_rate'] = vibe['success_rate']
                if vibe.get('avg_run_duration_sec') is not None:
                    self._gauges['vibe.avg_run_duration_sec'] = vibe['avg_run_duration_sec']
                self._gauges['vibe.tokens_total'] = int(vibe.get('tokens_total') or 0)
                self._gauges['vibe.cost_usd_total'] = float(vibe.get('cost_usd_total') or 0.0)
            counters = dict(self._counters)
            gauges = dict(self._gauges)
            events_total = self._seq
            events_kept = len(self._events)
        return {
            'uptime_sec': round(time.time() - self.started_at, 1),
            'events': {'total': events_total, 'kept': events_kept,
                       'retention': {'max_events': self.max_events, 'max_age_sec': self.max_age_sec}},
            'counters': counters,
            'gauges': gauges,
            'runs_kept': len(list(self._runs)),
            'runs_recent': self.runs(limit=20),
            'resources': sample_resources(),
            'vibe': vibe,
        }


def _event_epoch(ev):
    try:
        return datetime.strptime(ev['ts'], '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return time.time()


# --- ресурсы: честный «unsupported ≠ 0» -------------------------------------

def _sample_ram():
    """RAM used/total GB. supported=False + None на неподдерживаемой платформе."""
    try:
        if sys.platform == 'win32':
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                    ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                    ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                    ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                    ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
                ]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                total = st.ullTotalPhys / (1024 ** 3)
                used = (st.ullTotalPhys - st.ullAvailPhys) / (1024 ** 3)
                return {'supported': True, 'used_gb': round(used, 1), 'total_gb': round(total, 1)}
            return {'supported': False, 'used_gb': None, 'total_gb': None}
        if os.path.isfile('/proc/meminfo'):
            info = {}
            with open('/proc/meminfo', 'r', encoding='ascii', errors='replace') as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].endswith(':'):
                        try:
                            info[parts[0][:-1]] = int(parts[1]) * 1024
                        except ValueError:
                            pass
            total = info.get('MemTotal')
            avail = info.get('MemAvailable', info.get('MemFree'))
            if total and avail is not None:
                return {'supported': True,
                        'used_gb': round((total - avail) / (1024 ** 3), 1),
                        'total_gb': round(total / (1024 ** 3), 1)}
        return {'supported': False, 'used_gb': None, 'total_gb': None}
    except Exception:
        return {'supported': False, 'used_gb': None, 'total_gb': None}


_VRAM_SAMPLE_CACHE = {'value': None, 'ts': 0.0}
_VRAM_SAMPLE_TTL = 10.0
_VRAM_SAMPLE_UNSUPPORTED = {'supported': False, 'used_gb': None, 'total_gb': None, 'gpus': 0}


def _sample_vram():
    """VRAM used/total GB через nvidia-smi; unsupported → None (не 0).
    nvidia-smi — subprocess на сэмпл: кэш на _VRAM_SAMPLE_TTL снимает
    повторные спавны при частых obs-опросах (summary/dashboards/advisor)."""
    now = time.time()
    cached = _VRAM_SAMPLE_CACHE['value']
    if cached is not None and (now - _VRAM_SAMPLE_CACHE['ts']) < _VRAM_SAMPLE_TTL:
        return cached
    try:
        r = subprocess.run(
            ['nvidia-smi', '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=4,
        )
        if r.returncode == 0 and r.stdout.strip():
            used_mb, total_mb = [], []
            for line in r.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(',')]
                if len(parts) >= 2:
                    try:
                        used_mb.append(float(parts[0]))
                        total_mb.append(float(parts[1]))
                    except ValueError:
                        continue
            if used_mb and total_mb:
                value = {'supported': True,
                         'used_gb': round(sum(used_mb) / 1024, 1),
                         'total_gb': round(sum(total_mb) / 1024, 1),
                         'gpus': len(used_mb)}
                _VRAM_SAMPLE_CACHE.update({'value': value, 'ts': now})
                return value
        _VRAM_SAMPLE_CACHE.update({'value': dict(_VRAM_SAMPLE_UNSUPPORTED), 'ts': now})
        return dict(_VRAM_SAMPLE_UNSUPPORTED)
    except Exception:
        _VRAM_SAMPLE_CACHE.update({'value': dict(_VRAM_SAMPLE_UNSUPPORTED), 'ts': now})
        return dict(_VRAM_SAMPLE_UNSUPPORTED)


def sample_resources():
    return {'ram': _sample_ram(), 'vram': _sample_vram(),
            'platform': sys.platform, 'sampled_at': _ts_now()}



def _run_duration_sec(run):
    """Длительность vibe-run по created_at/finished_at ('%Y-%m-%dT%H:%M:%S', локальное время loop). None если нет данных."""
    try:
        fmt = '%Y-%m-%dT%H:%M:%S'
        c = str((run or {}).get('created_at') or '')
        f = str((run or {}).get('finished_at') or '')
        if not c or not f:
            return None
        return max(0.0, time.mktime(time.strptime(f, fmt)) - time.mktime(time.strptime(c, fmt)))
    except Exception:
        return None


def vibe_metrics(base_dir=None):
    """R-094 (VIBE-METRICS, lane21 issue #146): метрики vibe-циклов поверх OBS-01.

    Read-only: читает state vibe-циклов через core.vibe.load_state (без записи/инициализации loop).
    Метрики: успех первой итерации, success rate, задержки run'ов (avg/last), tokens/cost (если run их пишет),
    счётчики (runs_total/runs_success/applied/escalations/cancelled/heal_retries).
    Fail-open: нет state/ошибка чтения -> {'available': False, 'error': ...}."""
    out = {
        'available': False, 'error': '',
        'counters': {},
        'runs_total': 0, 'runs_success': 0, 'applied': 0, 'escalations': 0, 'cancelled': 0,
        'heal_retries': 0, 'first_iteration_success': 0,
        'first_iteration_success_rate': None, 'success_rate': None,
        'avg_run_duration_sec': None, 'last_run_duration_sec': None,
        'tokens_total': 0, 'cost_usd_total': 0.0,
    }
    try:
        from core import vibe as _vibe
        data, err = _vibe.load_state(base_dir)
        if err:
            out['error'] = str(err)
            return out
        data = data or _vibe.empty_state()
        counters = dict(data.get('counters') or {})
        out['counters'] = {str(k): int(v) for k, v in counters.items() if isinstance(v, (int, float))}
        total = out['counters'].get('runs_total', 0)
        first = out['counters'].get('first_iteration_success', 0)
        succ = out['counters'].get('runs_success', 0)
        out['runs_total'] = total
        out['runs_success'] = succ
        out['first_iteration_success'] = first
        out['applied'] = out['counters'].get('applied', 0)
        out['escalations'] = out['counters'].get('escalations', 0)
        out['cancelled'] = out['counters'].get('cancelled', 0)
        out['heal_retries'] = out['counters'].get('heal_retries', 0)
        out['first_iteration_success_rate'] = round(first / total, 4) if total else None
        out['success_rate'] = round(succ / total, 4) if total else None
        durations = []
        for r in (data.get('runs') or {}).values():
            if not isinstance(r, dict):
                continue
            try:
                out['tokens_total'] += int(r.get('tokens') or 0)
                out['cost_usd_total'] += float(r.get('cost_usd') or 0.0)
            except (TypeError, ValueError):
                pass
            d = _run_duration_sec(r)
            if d is not None:
                durations.append(d)
        if durations:
            out['avg_run_duration_sec'] = round(sum(durations) / len(durations), 3)
            out['last_run_duration_sec'] = round(durations[-1], 3)
        out['cost_usd_total'] = round(out['cost_usd_total'], 6)
        out['available'] = True
    except Exception as e:
        out['error'] = '%s: %s' % (type(e).__name__, str(e)[:120])
    return out

_STORE = ObsStore()


def store():
    return _STORE


def reset():
    """Сброс singleton (tests)."""
    global _STORE
    _STORE = ObsStore()
    return _STORE


def emit(kind, message='', level='info', correlation_id=None, **fields):
    return _STORE.emit(kind, message, level=level, correlation_id=correlation_id, **fields)


def query(limit=200, kind=None, correlation_id=None, level=None, search=None):
    return _STORE.query(limit=limit, kind=kind, correlation_id=correlation_id, level=level, search=search)


def inc(name, amount=1, **labels):
    return _STORE.inc(name, amount=amount, **labels)


def gauge(name, value):
    return _STORE.gauge(name, value)


def record_run(entry):
    return _STORE.record_run(entry)


def runs(limit=20):
    return _STORE.runs(limit=limit)


def snapshot_metrics():
    return _STORE.snapshot_metrics()


def vibe_metrics_snapshot(base_dir=None):
    return vibe_metrics(base_dir)
