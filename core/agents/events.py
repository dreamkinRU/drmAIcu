# -*- coding: utf-8 -*-
"""core.agents.events — R-059 (AGENT-03): Event Bus для inter-agent messaging.

Перечисленные события (ADR/roadmap §6, вариант claude):
`plan.created, step.started, tool.call, tool.result, file.diff, screen.snapshot,
router.switch, quota.warning, confirm.request, error, done` — плюс расширение `council.*`
( Lane6 COUNCIL, R-057: council.start / council.round / council.vote / council.verdict ).

- `emit(event, payload)` — валидация allowlist (unknown -> ValueError), redaction SEC-02,
  ring buffer с retention (max событий + max возраст), append-only запись в
  `data/agents/events.jsonl` (cap по размеру, symlink/reparse -> пропуск, fsync),
  эмит в `core/obs` (read-only, best-effort) и dispatch подписчикам.
- `subscribe(pattern, callback)` — pattern: точное событие, `prefix.*` или `*`; -> sub_id.
- `query(...)` — live ring buffer; `journal_read(...)` — read-only JSONL.

Модуль stdlib-only на уровне import (lazy: core.obs, api.shared, guards).
"""
import json
import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone

from guards import is_link_or_reparse

AGENTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'data', 'agents')
EVENTS_PATH = os.path.join(AGENTS_DIR, 'events.jsonl')

EVENT_TYPES = frozenset({
    'plan.created', 'step.started', 'tool.call', 'tool.result', 'file.diff',
    'screen.snapshot', 'router.switch', 'quota.warning', 'confirm.request',
    'error', 'done',
})
COUNCIL_EVENT_TYPES = frozenset({
    'council.start', 'council.round', 'council.vote', 'council.verdict',
})
ALL_EVENT_TYPES = EVENT_TYPES | COUNCIL_EVENT_TYPES

MAX_EVENTS = 1000
MAX_EVENT_AGE_SEC = 6 * 3600
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_JOURNAL_READ = 500

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')
_EVENT_RE = re.compile(r'^[a-z0-9]+(\.[a-z0-9_]+)*$')


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _redact(value):
    """SEC-02 redaction: api.shared.redact_text (lazy, без cycle), fallback — regex по ключам."""
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        return _SECRET_KEY_RE.sub('***', str(value or ''))


def redact_obj(obj):
    """Redaction рекурсивно: secret-ключи -> '***', строки -> _redact."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, str):
                out[key] = '***' if _SECRET_KEY_RE.search(key) else _redact(v)
            elif isinstance(v, (int, float, bool)) or v is None:
                out[key] = v
            else:
                out[key] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return _redact(obj)
    return obj


def is_known_event(event):
    return str(event or '') in ALL_EVENT_TYPES


def _match(pattern, event):
    pattern = str(pattern or '*')
    if pattern == '*':
        return True
    if pattern.endswith('.*'):
        return str(event).startswith(pattern[:-1])
    return pattern == event


class EventBus:
    """
    In-memory ring buffer + JSONL journal + подписки + эмит в core/obs (read-only).

    emit -> record {seq, ts, event, level, correlation_id, payload(redacted)}.
    Persist — best-effort: любые ошибки записи не роняют emit (bus не должен ломать агентов).
    """

    def __init__(self, path=None, max_events=MAX_EVENTS, max_age_sec=MAX_EVENT_AGE_SEC,
                 persist=True, obs_emit=True):
        self.path = str(path) if path else EVENTS_PATH
        self.max_events = int(max_events)
        self.max_age_sec = int(max_age_sec)
        self.persist = bool(persist)
        self.obs_emit = bool(obs_emit)
        self._events = deque(maxlen=self.max_events)
        self._subs = {}
        self._seq = 0
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- emit

    def emit(self, event, payload=None, correlation_id=None, level='info'):
        event = str(event or '')
        if not _EVENT_RE.match(event) or event not in ALL_EVENT_TYPES:
            raise ValueError('unknown event type: %r (allowlist: %s)' % (event, ', '.join(sorted(ALL_EVENT_TYPES))))
        with self._lock:
            self._seq += 1
            rec = {
                'seq': self._seq,
                'ts': _ts_now(),
                'event': event,
                'level': str(level or 'info'),
                'correlation_id': str(correlation_id or self._current_cid()),
                'payload': redact_obj(payload if payload is not None else {}),
            }
            self._events.append(rec)
            self._prune_locked()
            subs = [(sid, pat, cb) for sid, (pat, cb) in self._subs.items()]
        if self.persist:
            self._persist(rec)
        if self.obs_emit:
            try:
                from core import obs as _obs
                _obs.emit('agent.event', event, level=level if level in ('info', 'warning', 'error') else 'info',
                          event=event, seq=rec['seq'], correlation_id=rec['correlation_id'])
                _obs.inc('agents.event', event=event)
            except Exception:
                pass
        for sid, pat, cb in subs:
            if _match(pat, event):
                try:
                    cb(rec)
                except Exception:
                    pass
        return rec

    def _current_cid(self):
        try:
            from core import obs as _obs
            return _obs.current_correlation_id()
        except Exception:
            return ''

    def _prune_locked(self):
        cutoff = time.time() - self.max_age_sec
        while self._events and _epoch(self._events[0].get('ts', '')) < cutoff:
            self._events.popleft()

    def _persist(self, rec):
        try:
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
            if os.path.exists(self.path):
                if is_link_or_reparse(self.path):
                    return
                if os.path.getsize(self.path) > MAX_FILE_BYTES:
                    self._rotate_locked()
            line = json.dumps(rec, ensure_ascii=False, default=str) + '\n'
            with open(self.path, 'a', encoding='utf-8') as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            pass

    def _rotate_locked(self):
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            keep = lines[-MAX_JOURNAL_READ:]
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.writelines(keep)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except Exception:
            pass

    # ---------------------------------------------------------- subscribe

    def subscribe(self, pattern='*', callback=None):
        """pattern: точное событие | 'prefix.*' | '*'. -> sub_id. callback(record)."""
        if not callable(callback):
            raise ValueError('callback required')
        sid = uuid.uuid4().hex[:16]
        with self._lock:
            self._subs[sid] = (str(pattern or '*'), callback)
        return sid

    def unsubscribe(self, sub_id):
        with self._lock:
            return self._subs.pop(str(sub_id), None) is not None

    def subscriber_count(self, pattern=None):
        with self._lock:
            if pattern is None:
                return len(self._subs)
            return sum(1 for pat, _ in self._subs.values() if _match(pattern, pat) or pat == pattern)

    # ------------------------------------------------------------- query

    def query(self, limit=200, event=None, correlation_id=None):
        """Live ring buffer (read-only): последние limit событий, фильтры по event/correlation_id."""
        with self._lock:
            self._prune_locked()
            rows = list(self._events)
        if event:
            rows = [r for r in rows if r.get('event') == event]
        if correlation_id:
            rows = [r for r in rows if r.get('correlation_id') == correlation_id]
        try:
            limit = max(1, min(int(limit), self.max_events))
        except (TypeError, ValueError):
            limit = 200
        return rows[-limit:]

    def journal_read(self, limit=MAX_JOURNAL_READ, event=None, correlation_id=None):
        """Read-only JSONL journal (последние limit строк, фильтры). Symlink -> []."""
        if not os.path.exists(self.path) or is_link_or_reparse(self.path):
            return []
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        except OSError:
            return []
        try:
            limit = max(1, min(int(limit), MAX_JOURNAL_READ))
        except (TypeError, ValueError):
            limit = MAX_JOURNAL_READ
        rows = []
        for ln in lines[-limit:]:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
        if event:
            rows = [r for r in rows if r.get('event') == event]
        if correlation_id:
            rows = [r for r in rows if r.get('correlation_id') == correlation_id]
        return rows

    def stats(self):
        with self._lock:
            self._prune_locked()
            kept = len(self._events)
            total = self._seq
            subs = len(self._subs)
        persisted = False
        size = 0
        try:
            if os.path.exists(self.path) and not is_link_or_reparse(self.path):
                persisted = True
                size = os.path.getsize(self.path)
        except OSError:
            pass
        return {
            'path': self.path,
            'events': {'total': total, 'kept': kept,
                       'retention': {'max_events': self.max_events, 'max_age_sec': self.max_age_sec}},
            'subscribers': subs,
            'persisted': persisted,
            'journal_bytes': size,
            'event_types': sorted(ALL_EVENT_TYPES),
        }

    def clear(self):
        """Сброс ring buffer + подписок (tests). Journal-файл не трогаем."""
        with self._lock:
            self._events.clear()
            self._subs.clear()
            self._seq = 0


def _epoch(ts):
    try:
        return datetime.strptime(ts, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return time.time()


_BUS = EventBus()


def get_bus():
    return _BUS


def set_bus(bus):
    global _BUS
    _BUS = bus if isinstance(bus, EventBus) else EventBus()
    return _BUS


def reset_bus(path=None):
    """Новый singleton (tests); path=None -> дефолтный data/agents/events.jsonl."""
    global _BUS
    _BUS = EventBus(path=path)
    return _BUS


def emit(event, payload=None, correlation_id=None, level='info'):
    return _BUS.emit(event, payload=payload, correlation_id=correlation_id, level=level)


def query(limit=200, event=None, correlation_id=None):
    return _BUS.query(limit=limit, event=event, correlation_id=correlation_id)


def journal_read(limit=MAX_JOURNAL_READ, event=None, correlation_id=None):
    return _BUS.journal_read(limit=limit, event=event, correlation_id=correlation_id)


def subscribe(pattern='*', callback=None):
    return _BUS.subscribe(pattern=pattern, callback=callback)
