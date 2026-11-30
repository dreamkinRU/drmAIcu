# -*- coding: utf-8 -*-
"""lane57 R-178 (MEMORY-PERSONA, issue #206, wave 9 §9.4): профили памяти агента (persona), export/import, TTL per-fact.

State: data/memory/profiles.json — envelope STORAGE_CONTRACT §8.1 {owner, schema_version, data}
(atomic replace через guards.atomic_write_json, fail-closed на unknown schema через guards.load_json_storage,
write-guard guards.storage_write_guard — no downgrade; backup profiles.json.bak перед перезаписью).

Профиль: {id, name, persona, prefs, styles, created, updated}. Сессии: sessions {session_id: {profile_id, started}},
active_session — привязка профиля к сессии; persona_for_session() — применяется к новым сессиям.

TTL per-fact — в core/memory (memory.jsonl): ttl/expires_at, read_rows() исключает expired из контекста,
purge_expired() — «забывание» по TTL; ручное удаление — forget_fact().

Export/import: JSON {format, version, exported_at, profiles, facts} — redaction секретов
(core.audit.scan_for_secrets + redaction строк), без путей к проекту, без cloud (privacy_mode ON — только локально).
Import — валидация схемы fail-closed (unknown format/version → reject, no downgrade).

Метрики OBS-01: memory.profile.*, memory.export/import (+ memory.export.large warn-алерт при большом export),
memory.forget.manual/ttl, gauge memory.facts.active.

Модуль stdlib-only на import (obs/privacy/audit — lazy).
"""
import json
import os
import re
import threading
import time
import uuid

from guards import atomic_write_json, is_link_or_reparse, load_json_storage, storage_envelope, storage_write_guard

OWNER = 'core/memory/profiles'
SCHEMA_VERSION = 1

EXPORT_FORMAT = 'drmaicu-memory-export'
EXPORT_VERSION = 1

DEFAULT_PROFILE_ID = 'default'
DEFAULT_PROFILE_NAME = 'default'

MAX_PROFILE_COUNT = 100
MAX_NAME = 64
MAX_PERSONA = 8000
MAX_TEXT = 4000
MAX_DICT_ITEMS = 50

LARGE_EXPORT_BYTES = 1024 * 1024

_lock = threading.RLock()

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')
_SAFE_ID_RE = re.compile(r'^[0-9a-zA-Z_-]{1,32}$')


def _base():
    return os.environ.get('DRMAICU_BASE') or os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def profiles_path(base=None):
    return os.path.join(base or _base(), 'data', 'memory', 'profiles.json')


def _obs():
    try:
        from core import obs
        return obs
    except Exception:
        return None


def _redact_text(value):
    """SEC-02 redaction: api.shared.redact_text (lazy), fallback — локальный regex."""
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        text = str(value or '')
        text = re.sub(r'(?i)(https?://)[^/@\s:]+:[^/@\s]+@', r'\1***@', text)
        text = re.sub(r'(?i)(authorization\s*:\s*bearer\s+)\S+', r'\1***', text)
        text = re.sub(r'(?i)([?&](?:access_token|token|password|passwd|secret|api_key|apikey|signature)=)[^&\s]+', r'\1***', text)
        text = re.sub(r'(?i)\b(password|passwd|token|secret|api[_-]?key|key)\s*([=:]\s*)["\']?[^\s"\'&,]+', r'\1\2***', text)
        return text


def _redact_obj(obj):
    """Рекурсивная redaction: secret-ключи -> '***', строки -> redact_text (без секретов в state/export)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, str):
                out[key] = '***' if _SECRET_KEY_RE.search(key) else _redact_text(v)
            else:
                out[key] = _redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [_redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return _redact_text(obj)
    return obj


def _scan_secrets(text):
    """core.audit.scan_for_secrets (lazy) -> [patterns]; fallback — локальные паттерны."""
    try:
        from core.audit import scan_for_secrets
        return list(scan_for_secrets(text))
    except Exception:
        pats = (
            re.compile(r'(?i)bearer\s+[A-Za-z0-9._~+/=-]{10,}'),
            re.compile(r'\bsk-[A-Za-z0-9_-]{16,}'),
            re.compile(r'(?i)["\'](?:api[_-]?key|token|secret|password|passwd)["\']\s*:\s*["\'][^"\'}\s]{8,}["\']'),
        )
        return [p.pattern for p in pats if p.search(text or '')]


def _inc(name, amount=1):
    obs = _obs()
    if obs is not None:
        try:
            obs.inc(name, amount)
        except Exception:
            pass


def _emit(kind, message, level='info', **fields):
    obs = _obs()
    if obs is not None:
        try:
            obs.emit(kind, message, level=level, **fields)
        except Exception:
            pass


def _gauge(name, value):
    obs = _obs()
    if obs is not None:
        try:
            obs.gauge(name, value)
        except Exception:
            pass


def _default_state():
    now = time.time()
    prof = {'id': DEFAULT_PROFILE_ID, 'name': DEFAULT_PROFILE_NAME, 'persona': '', 'prefs': {}, 'styles': {},
            'created': now, 'updated': now}
    return {'profiles': {DEFAULT_PROFILE_ID: prof}, 'sessions': {}, 'active_session': '',
            'default_profile': DEFAULT_PROFILE_ID}


def _load(base=None):
    """-> {'state': OK|MISSING|CORRUPT|UNKNOWN_SCHEMA, 'data': dict|None, 'error': str}. Fail-closed на unknown schema."""
    res = load_json_storage(profiles_path(base), SCHEMA_VERSION)
    data = res.get('data')
    if res['state'] == 'OK':
        if isinstance(data, dict) and isinstance(data.get('profiles'), dict):
            return {'state': 'OK', 'data': data, 'error': ''}
        return {'state': 'CORRUPT', 'data': None, 'error': 'data.profiles missing or not an object'}
    return {'state': res['state'], 'data': None, 'error': res.get('error', '')}


def _state_or_default(base=None):
    """R-144 fail-closed: CORRUPT/UNKNOWN_SCHEMA -> default state (агент работает с default-профилем, память не теряется)."""
    r = _load(base)
    if r['state'] == 'OK':
        return r['state'], r['data'], ''
    return r['state'], _default_state(), r.get('error', '')


def _backup(path):
    """R-144: backup существующего state перед перезаписью (best effort, .bak)."""
    try:
        if os.path.exists(path) and not is_link_or_reparse(path):
            with open(path, 'rb') as f:
                raw = f.read()
            bak = path + '.bak'
            try:
                with open(bak, 'xb') as f:
                    f.write(raw)
            except FileExistsError:
                with open(bak, 'wb') as f:
                    f.write(raw)
    except OSError:
        pass


def _save(data, base=None):
    """Envelope-write: write-guard (no downgrade) + backup + atomic replace. Raises ValueError на fail-closed state."""
    path = profiles_path(base)
    err = storage_write_guard(path, SCHEMA_VERSION)
    if err:
        raise ValueError(err)
    clean = _redact_obj(data)
    with _lock:
        _backup(path)
        atomic_write_json(path, storage_envelope(OWNER, clean, SCHEMA_VERSION))


def _norm_name(name):
    n = str(name or '').strip()
    if not n:
        raise ValueError('name required')
    return n[:MAX_NAME]


def _norm_persona(persona):
    return str(persona or '')[:MAX_PERSONA]


def _norm_dict(value, what):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError('%s must be an object' % what)
    out = {}
    for k, v in list(value.items())[:MAX_DICT_ITEMS]:
        key = str(k)[:64]
        if isinstance(v, str):
            out[key] = v[:2000]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[key] = v
        else:
            out[key] = json.dumps(v, ensure_ascii=False, default=str)[:2000]
    return out


def _public_profile(p, active_pid):
    return {'id': str(p.get('id') or ''), 'name': str(p.get('name') or ''),
            'persona': str(p.get('persona') or ''), 'prefs': p.get('prefs') or {}, 'styles': p.get('styles') or {},
            'created': p.get('created'), 'updated': p.get('updated'), 'is_active': p.get('id') == active_pid}


def _active_profile_id(data):
    sessions = data.get('sessions') or {}
    active = data.get('active_session') or ''
    pid = (sessions.get(active) or {}).get('profile_id')
    return pid or data.get('default_profile') or DEFAULT_PROFILE_ID


def list_profiles(base=None):
    """Read-only: профили + привязка к сессии. Fail-closed: при CORRUPT/UNKNOWN_SCHEMA — default-профиль."""
    state, data, err = _state_or_default(base)
    active_pid = _active_profile_id(data)
    out = [_public_profile(p, active_pid) for p in sorted((data.get('profiles') or {}).values(), key=lambda p: str(p.get('name') or ''))
           if isinstance(p, dict) and p.get('id')]
    return {'state': state, 'error': err, 'profiles': out,
            'active_session': data.get('active_session') or '', 'active_profile': active_pid,
            'default_profile': data.get('default_profile') or DEFAULT_PROFILE_ID}


def get_profile(pid, base=None):
    state, data, err = _state_or_default(base)
    p = (data.get('profiles') or {}).get(str(pid or ''))
    if not isinstance(p, dict):
        return None
    return _public_profile(p, _active_profile_id(data))


def _require_writable(base=None):
    """R-144/R-145 fail-closed: запись запрещена поверх CORRUPT/UNKNOWN_SCHEMA (no downgrade, backup сохранён)."""
    state, data, err = _state_or_default(base)
    if state not in ('OK', 'MISSING'):
        raise ValueError('profiles state %s — fail-closed, write refused: %s' % (state, err))
    return data


def _writable_or_err(base):
    try:
        return None, _require_writable(base)
    except ValueError as e:
        return {'ok': False, 'code': 'state_fail_closed', 'error': str(e)}, None


def create_profile(name, persona='', prefs=None, styles=None, base=None):
    """Создать профиль. -> {'ok', 'profile'}; fail-closed {'ok': False, 'code': 'state_fail_closed'} на CORRUPT/UNKNOWN_SCHEMA."""
    name = _norm_name(name)
    err, data = _writable_or_err(base)
    if err:
        return err
    with _lock:
        if len(data.get('profiles') or {}) >= MAX_PROFILE_COUNT:
            return {'ok': False, 'error': 'profile limit %d' % MAX_PROFILE_COUNT}
        pid = uuid.uuid4().hex[:12]
        now = time.time()
        prof = {'id': pid, 'name': name, 'persona': _norm_persona(persona),
                'prefs': _norm_dict(prefs, 'prefs'), 'styles': _norm_dict(styles, 'styles'),
                'created': now, 'updated': now}
        data.setdefault('profiles', {})[pid] = prof
        _save(data, base)
    _inc('memory.profile.create')
    _emit('memory.profile.create', 'memory profile created: %s' % name, profile_id=pid, name=name)
    return {'ok': True, 'profile': _public_profile(prof, _active_profile_id(data))}


def update_profile(pid, name=None, persona=None, prefs=None, styles=None, base=None):
    """Обновить профиль (только указанные поля). -> {'ok', 'profile'}."""
    err, data = _writable_or_err(base)
    if err:
        return err
    with _lock:
        prof = (data.get('profiles') or {}).get(str(pid or ''))
        if not isinstance(prof, dict):
            return {'ok': False, 'error': 'not found: %s' % pid}
        if name is not None:
            prof['name'] = _norm_name(name)
        if persona is not None:
            prof['persona'] = _norm_persona(persona)
        if prefs is not None:
            prof['prefs'] = _norm_dict(prefs, 'prefs')
        if styles is not None:
            prof['styles'] = _norm_dict(styles, 'styles')
        prof['updated'] = time.time()
        _save(data, base)
    _inc('memory.profile.update')
    _emit('memory.profile.update', 'memory profile updated: %s' % pid, profile_id=str(pid))
    return {'ok': True, 'profile': _public_profile(prof, _active_profile_id(data))}


def delete_profile(pid, base=None):
    """Удалить профиль (нельзя default/active). -> {'ok'}."""
    err, data = _writable_or_err(base)
    if err:
        return err
    with _lock:
        pid = str(pid or '')
        profs = data.get('profiles') or {}
        if pid == (data.get('default_profile') or DEFAULT_PROFILE_ID):
            return {'ok': False, 'error': 'cannot delete default profile'}
        if pid == _active_profile_id(data):
            return {'ok': False, 'error': 'cannot delete active profile'}
        if pid not in profs:
            return {'ok': False, 'error': 'not found: %s' % pid}
        profs.pop(pid, None)
        _save(data, base)
    _inc('memory.profile.delete')
    _emit('memory.profile.delete', 'memory profile deleted: %s' % pid, profile_id=pid)
    return {'ok': True, 'removed': pid}


def bind_session(session_id=None, profile_id=None, base=None):
    """Привязка профиля к сессии (новой, если session_id не задан). -> {'ok', 'session_id', 'profile_id'}."""
    err, data = _writable_or_err(base)
    if err:
        return err
    with _lock:
        sid = str(session_id or '').strip()[:64] or uuid.uuid4().hex[:12]
        pid = str(profile_id or '').strip() or _active_profile_id(data)
        if pid not in (data.get('profiles') or {}):
            return {'ok': False, 'error': 'unknown profile: %s' % pid}
        data.setdefault('sessions', {})[sid] = {'profile_id': pid, 'started': time.time()}
        data['active_session'] = sid
        _save(data, base)
    _inc('memory.profile.activate')
    _emit('memory.profile.activate', 'session %s bound to profile %s' % (sid, pid), session_id=sid, profile_id=pid)
    return {'ok': True, 'session_id': sid, 'profile_id': pid}


def set_active_profile(pid, base=None):
    """Выбрать активный профиль для новой активной сессии (UI select). -> bind_session(profile_id=pid)."""
    return bind_session(session_id=None, profile_id=pid, base=base)


def persona_for_session(session_id=None, base=None):
    """Профиль, применяемый к (новой) сессии: persona + prefs + styles -> prompt-фрагмент. Read-only."""
    state, data, err = _state_or_default(base)
    sid = str(session_id or '').strip()[:64]
    sessions = data.get('sessions') or {}
    if sid and sid in sessions:
        pid = sessions[sid].get('profile_id')
    else:
        pid = _active_profile_id(data)
    prof = (data.get('profiles') or {}).get(pid) or (data.get('profiles') or {}).get(DEFAULT_PROFILE_ID) or {}
    persona = str(prof.get('persona') or '')
    prefs = prof.get('prefs') or {}
    styles = prof.get('styles') or {}
    lines = []
    if persona:
        lines.append(persona)
    for k in sorted(prefs):
        lines.append('%s: %s' % (k, prefs[k]))
    for k in sorted(styles):
        lines.append('style %s: %s' % (k, styles[k]))
    prompt = '\n'.join(lines)
    return {'ok': True, 'state': state, 'error': err, 'session_id': sid or (data.get('active_session') or ''),
            'profile_id': pid, 'name': prof.get('name') or '', 'persona': persona, 'prefs': prefs, 'styles': styles,
            'prompt': prompt}


def active_facts(base=None, include_expired=False, now=None):
    """Факты для контекста: TTL-expired не попадают (R-141)."""
    from core.memory import read_rows
    rows = read_rows(base=base, include_expired=include_expired, now=now)
    _gauge('memory.facts.active', len(rows))
    return rows


def purge_expired_facts(base=None, now=None):
    """TTL-«забывание»: удалить expired факты из memory.jsonl. -> {'ok', 'removed'}."""
    from core.memory import purge_expired
    r = purge_expired(base=base, now=now)
    _inc('memory.forget.ttl', r.get('removed') or 0)
    _emit('memory.forget.ttl', 'TTL purge: removed %s expired facts' % r.get('removed'), removed=r.get('removed'))
    return r


def forget_fact(mid, base=None):
    """Ручное удаление факта по id. -> {'ok', 'removed'}."""
    from core.memory import forget
    r = forget(mid, base=base)
    if r.get('ok'):
        _inc('memory.forget.manual')
        _emit('memory.forget.manual', 'fact forgotten: %s' % mid, fact_id=str(mid))
    return r


def set_fact_ttl(mid, ttl, base=None):
    from core.memory import set_fact_ttl as _s
    return _s(mid, ttl, base=base)


def _sanitize_profile_row(p):
    """Нормализация профиля из export: строгие поля, id регенерируется при невалидном. -> dict|None."""
    if not isinstance(p, dict):
        return None
    pid = str(p.get('id') or '')
    if not _SAFE_ID_RE.match(pid):
        pid = uuid.uuid4().hex[:12]
    name = str(p.get('name') or '').strip()[:MAX_NAME] or pid
    now = time.time()
    return {'id': pid, 'name': name, 'persona': _norm_persona(p.get('persona')),
            'prefs': _norm_dict(p.get('prefs'), 'prefs'), 'styles': _norm_dict(p.get('styles'), 'styles'),
            'created': float(p.get('created') or now), 'updated': float(p.get('updated') or now)}


def _sanitize_fact_row(f):
    if not isinstance(f, dict):
        return None
    fid = str(f.get('id') or '')
    if not _SAFE_ID_RE.match(fid):
        fid = uuid.uuid4().hex[:12]
    text = str(f.get('text') or '').strip()[:MAX_TEXT]
    if not text:
        return None
    return {'id': fid, 'text': text, 'tags': [str(t) for t in (f.get('tags') or [])][:20],
            'ts': float(f.get('ts') or time.time()), 'ttl': f.get('ttl')}


def validate_export(payload):
    """Fail-closed валидация export-схемы. -> (ok, errors, normalized payload). Unknown format/version -> reject."""
    if not isinstance(payload, dict):
        return False, ['payload is not a JSON object'], None
    if payload.get('format') != EXPORT_FORMAT:
        return False, ['unknown format %r (fail-closed)' % (payload.get('format'),)], None
    if payload.get('version') != EXPORT_VERSION:
        return False, ['unknown version %r (expected %r, fail-closed, no downgrade)' % (payload.get('version'), EXPORT_VERSION)], None
    errors = []
    profiles = payload.get('profiles')
    facts = payload.get('facts')
    if not isinstance(profiles, list):
        errors.append('profiles must be a list')
        profiles = []
    if not isinstance(facts, list):
        errors.append('facts must be a list')
        facts = []
    norm_profiles = [p for p in (_sanitize_profile_row(x) for x in profiles) if p]
    norm_facts = [f for f in (_sanitize_fact_row(x) for x in facts) if f]
    if errors:
        return False, errors, None
    return True, [], {'format': EXPORT_FORMAT, 'version': EXPORT_VERSION,
                      'exported_at': str(payload.get('exported_at') or ''),
                      'profiles': norm_profiles, 'facts': norm_facts}


def export_memory(base=None, include_expired=False):
    """Read-only export памяти+профилей в JSON (redaction секретов, без путей к проекту, local-only без cloud).

    -> {'ok', 'export', 'bytes', 'redacted', 'privacy_mode', 'scope', 'state'}.
    """
    state, data, err = _state_or_default(base)
    active_pid = _active_profile_id(data)
    profiles = [_public_profile(p, active_pid) for p in (data.get('profiles') or {}).values() if isinstance(p, dict)]
    facts = active_facts(base=base, include_expired=include_expired)
    payload = {'format': EXPORT_FORMAT, 'version': EXPORT_VERSION, 'exported_at': time.time(),
               'profiles': profiles, 'facts': facts}
    payload = _redact_obj(payload)
    raw = json.dumps(payload, ensure_ascii=False)
    found = _scan_secrets(raw)
    redacted = len(found)
    if found:
        for pat in found:
            try:
                raw = re.sub(pat, '***', raw)
            except re.error:
                pass
        payload = json.loads(raw)
    nbytes = len(raw.encode('utf-8'))
    _inc('memory.export')
    _gauge('memory.export.bytes.last', nbytes)
    if nbytes > LARGE_EXPORT_BYTES:
        _inc('memory.export.large')
        _emit('memory.export.large', 'large memory export: %d bytes (> %d)' % (nbytes, LARGE_EXPORT_BYTES),
              level='warn', bytes=nbytes, threshold=LARGE_EXPORT_BYTES)
    try:
        from core import privacy
        privacy_mode = bool(privacy.is_enabled())
    except Exception:
        privacy_mode = False
    return {'ok': True, 'export': payload, 'bytes': nbytes, 'redacted': redacted,
            'privacy_mode': privacy_mode, 'scope': 'local-only (no cloud send; privacy_mode ON -> local export only)',
            'state': state, 'error': err}


def import_memory(payload, base=None):
    """Импорт export-payload: schema fail-closed (unknown → reject), затем merge (upsert профилей, append фактов).

    -> {'ok', 'imported_profiles', 'imported_facts', 'skipped'} или {'ok': False, 'code', 'error'}.
    """
    ok, errors, norm = validate_export(payload)
    if not ok:
        _inc('memory.import.rejected')
        _emit('memory.import.rejected', 'memory import rejected: %s' % '; '.join(errors), level='warn')
        return {'ok': False, 'code': 'invalid_schema', 'error': '; '.join(errors)}
    err, data = _writable_or_err(base)
    if err:
        _inc('memory.import.rejected')
        return err
    norm = _redact_obj(norm)
    with _lock:
        profs = data.setdefault('profiles', {})
        imported_profiles = 0
        for p in norm['profiles']:
            if p['id'] in profs:
                profs[p['id']].update({'name': p['name'], 'persona': p['persona'], 'prefs': p['prefs'],
                                       'styles': p['styles'], 'updated': time.time()})
            else:
                profs[p['id']] = p
            imported_profiles += 1
        _save(data, base)
    from core.memory import append_rows
    r = append_rows(norm['facts'], base=base)
    _inc('memory.import')
    _emit('memory.import', 'memory import: profiles=%d facts=%d skipped=%d' % (imported_profiles, r.get('appended'), r.get('skipped')),
          imported_profiles=imported_profiles, imported_facts=r.get('appended'))
    return {'ok': True, 'imported_profiles': imported_profiles, 'imported_facts': r.get('appended'),
            'skipped': r.get('skipped')}
