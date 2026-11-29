# -*- coding: utf-8 -*-
"""core.skills.contract_v2 — SKILL-02 contract v2 (R-074, lane12 SKILL2, issue #127).

Контракт скилла v2 поверх формата v1.0 (ADR-11): ID (name), версия, класс доступа
READ/WRITE/CRITICAL, schema-validated параметры (tool.schema.json, как в v1). Валидация при
загрузке — fail closed (невалидный v2-скилл попадает в список с valid:false/errors, exec отклоняется).
Обратная совместимость: v1-скиллы (без contract/access и mapping-entries) валидируются и исполняются
как раньше (format_version "1.0", access резолвится из permission level gateway); skill = переиспользование
существующего механизма Capability Gateway, а не второе исполнение.

v2 frontmatter (доп. ключи `contract` и `access`; capabilities — список строк И/ИЛИ mapping-entries):

    ---
    name: file-ops
    version: 2.0.0
    contract: "2.0"
    description: File skills within FILE-01 boundaries
    author: drmAIcu
    access: READ
    capabilities:
      - target: files.read
        access: READ
      - target: files.write
        access: WRITE
      - target: files.delete
        access: CRITICAL
    ---

Файловые скиллы (R-075): capabilities с target в reserved-namespace `files.*` (FILE_CAPS) —
операции из core/skills/fileskill.py в границах FILE-01; регистрируются в Gateway как обычные
capabilities `<skill>.<cap>`; установка — ТОЛЬКО через signed marketplace package (rev/validate
обязателен, manager отклоняет unsigned local create/import с code `marketplace_required`).
"""
from .models import (CAP_ENTRY_KEYS, CAPABILITY_ID_RE, MAX_CAPABILITIES, SKILL_FORMAT_VERSION,
                     dump_frontmatter, validate_meta)

CONTRACT_VERSION = '2.0'

ACCESS_CLASSES = ('READ', 'WRITE', 'CRITICAL')
ACCESS_RANK = {'READ': 0, 'WRITE': 1, 'CRITICAL': 2}
ACCESS_POLICY = {'READ': 'auto', 'WRITE': 'confirm', 'CRITICAL': 'critical'}

FILES_NAMESPACE = 'files.'
FILE_CAPS = {
    'files.read': 'READ',
    'files.search': 'READ',
    'files.list': 'READ',
    'files.write': 'WRITE',
    'files.delete': 'CRITICAL',
}

def is_v2_meta(meta):
    """True — frontmatter содержит v2-маркеры (contract/access или mapping-entries в capabilities)."""
    if not isinstance(meta, dict):
        return False
    if meta.get('contract') is not None or meta.get('access') is not None:
        return True
    caps = meta.get('capabilities')
    return isinstance(caps, list) and any(isinstance(c, dict) for c in caps)


def contract_version_of(meta):
    """-> '2.0' для v2-meta, иначе SKILL_FORMAT_VERSION ('1.0')."""
    return CONTRACT_VERSION if is_v2_meta(meta) else SKILL_FORMAT_VERSION


def normalize_access(value):
    """-> 'READ'|'WRITE'|'CRITICAL' | None (невалидный класс → None, fail closed вызывающим)."""
    if not isinstance(value, str):
        return None
    v = value.strip().upper()
    return v if v in ACCESS_CLASSES else None


def parse_capability_entry(entry, skill_access, errors, where):
    """-> {'target': str, 'access': str|None} | None. v1-строка наследует skill-level access."""
    if isinstance(entry, str):
        t = entry.strip()
        if not CAPABILITY_ID_RE.match(t):
            errors.append('%s: invalid capability target: %r (expected <plugin>.<cap>)' % (where, entry))
            return None
        return {'target': t, 'access': skill_access}
    if isinstance(entry, dict):
        extra = sorted(set(entry) - set(CAP_ENTRY_KEYS))
        if extra:
            errors.append('%s: unknown capability entry keys: %s (allowed: %s)' % (where, ', '.join(extra), ', '.join(CAP_ENTRY_KEYS)))
            return None
        t = entry.get('target')
        if not isinstance(t, str) or not CAPABILITY_ID_RE.match(t):
            errors.append('%s: capability entry needs a valid "target" (<plugin>.<cap>): %r' % (where, entry))
            return None
        acc = entry.get('access', skill_access)
        if acc is not None and normalize_access(acc) is None:
            errors.append('%s: invalid access class: %r (allowed: %s)' % (where, acc, ', '.join(ACCESS_CLASSES)))
            return None
        return {'target': t, 'access': normalize_access(acc) if acc is not None else skill_access}
    errors.append('%s: capability entry must be a string or a mapping {target, access}: %r' % (where, entry))
    return None


def validate_contract(meta, dir_name=None):
    """
    Полная валидация контракта (v1 backward compatible + v2) при загрузке → errors:list[str]. Fail closed:
    невалидный контракт → skill в списке с valid:false, exec отклоняется.
    """
    if not isinstance(meta, dict):
        return ['frontmatter must be a mapping']
    if not is_v2_meta(meta):
        return validate_meta(meta, dir_name)
    base = {k: v for k, v in meta.items() if k != 'capabilities'}
    errors = [e for e in validate_meta(base, dir_name) if not e.startswith('capabilities must be')]
    contract = meta.get('contract')
    if contract is not None and str(contract) != CONTRACT_VERSION:
        errors.append('unsupported contract version: %r (expected %r)' % (contract, CONTRACT_VERSION))
    raw_access = meta.get('access')
    skill_access = normalize_access(raw_access) if raw_access is not None else None
    if raw_access is not None and skill_access is None:
        errors.append('invalid skill access class: %r (allowed: %s)' % (raw_access, ', '.join(ACCESS_CLASSES)))
    caps = meta.get('capabilities')
    if not isinstance(caps, list) or not caps:
        errors.append('capabilities must be a non-empty list of targets/mappings')
        return errors
    if len(caps) > MAX_CAPABILITIES:
        errors.append('too many capabilities: %d (max %d)' % (len(caps), MAX_CAPABILITIES))
    seen = {}
    for i, entry in enumerate(caps):
        parsed = parse_capability_entry(entry, skill_access, errors, 'capabilities[%d]' % i)
        if parsed is None:
            continue
        t = parsed['target']
        if t in seen:
            errors.append('duplicate capability target: %r' % t)
            continue
        acc = parsed['access']
        if acc is None:
            errors.append('capability %r has no access class — set "access" on the entry or skill-level (fail closed)' % t)
        seen[t] = acc
        cap_name = t.partition('.')[2]
        for other in seen:
            if other != t and other.partition('.')[2] == cap_name:
                errors.append('capability name collision: %r and %r both map to <skill>.%s' % (other, t, cap_name))
        if t.startswith(FILES_NAMESPACE):
            builtin = FILE_CAPS.get(t)
            if builtin is None:
                errors.append('unknown file capability: %r (allowed: %s)' % (t, ', '.join(sorted(FILE_CAPS))))
            elif acc is not None and acc != builtin:
                errors.append('file capability %r must declare access %s (declared %r)' % (t, builtin, acc))
    return errors


def migrate_v1_to_v2(meta, default_access='READ'):
    """
    Миграция v1-meta → v2-meta: contract '2.0', skill-level access (default READ),
    capabilities нормализуются в mapping-entries {target, access} (files.* получают builtin-класс).
    """
    if not isinstance(meta, dict):
        return {}
    out = dict(meta)
    out['contract'] = CONTRACT_VERSION
    skill_access = normalize_access(meta.get('access')) or normalize_access(default_access) or 'READ'
    out['access'] = skill_access
    caps = []
    for entry in meta.get('capabilities') or []:
        if isinstance(entry, str) and CAPABILITY_ID_RE.match(entry):
            acc = FILE_CAPS.get(entry, skill_access) if entry.startswith(FILES_NAMESPACE) else skill_access
            caps.append({'target': entry, 'access': acc})
        elif isinstance(entry, dict) and isinstance(entry.get('target'), str) and CAPABILITY_ID_RE.match(entry['target']):
            t = entry['target']
            acc = normalize_access(entry.get('access')) or (FILE_CAPS.get(t) if t.startswith(FILES_NAMESPACE) else None) or skill_access
            caps.append({'target': t, 'access': acc})
    out['capabilities'] = caps
    return out


def dump_v2(meta):
    """Сериализация v2-meta обратно в frontmatter-блок (round-trip через models.dump_frontmatter)."""
    return dump_frontmatter(meta)


def resolve_access(declared, gateway_level=None):
    """Effective access class = max(declared, gateway permission level) — fail closed в сторону сильного."""
    d = normalize_access(declared) or 'READ'
    g = normalize_access(gateway_level)
    if g is None:
        return d
    return d if ACCESS_RANK[d] >= ACCESS_RANK[g] else g


def policy_for_access(access):
    """access class → gateway policy: READ→auto, WRITE→confirm, CRITICAL→critical."""
    return ACCESS_POLICY.get(normalize_access(access) or 'READ', 'auto')


def contract_info(meta):
    """Публичный contract-объект для API/UI (GET /api/skills/{name}, /api/skills/contract)."""
    skill_access = normalize_access(meta.get('access')) if isinstance(meta, dict) else None
    caps = []
    if isinstance(meta, dict) and isinstance(meta.get('capabilities'), list):
        for entry in meta['capabilities']:
            if isinstance(entry, str):
                caps.append({'target': entry, 'access': skill_access})
            elif isinstance(entry, dict):
                caps.append({'target': entry.get('target'),
                             'access': normalize_access(entry.get('access')) or skill_access})
    return {
        'contract_version': contract_version_of(meta),
        'access': skill_access,
        'capabilities': caps,
        'access_classes': list(ACCESS_CLASSES),
        'file_capabilities': dict(FILE_CAPS),
        'files_namespace': FILES_NAMESPACE,
    }


def describe():
    """Описание контракта v2 для GET /api/skills/contract."""
    return {
        'contract_version': CONTRACT_VERSION,
        'v1_format_version': SKILL_FORMAT_VERSION,
        'access_classes': list(ACCESS_CLASSES),
        'access_policy': dict(ACCESS_POLICY),
        'file_capabilities': dict(FILE_CAPS),
        'files_namespace': FILES_NAMESPACE,
        'backward_compatible': True,
        'note': 'v1 skills (format 1.0) load and exec unchanged; v2 adds contract/access classes, fail closed at load',
    }
