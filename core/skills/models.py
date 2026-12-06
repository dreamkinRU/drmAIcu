# -*- coding: utf-8 -*-
"""core.skills.models \u2014 SKILL-01 (R-038): модель skill-манифеста (stdlib-only).

Формат навыка v1.0 (ADR-11): data/skills/<name>/skill.md + data/skills/<name>/tool.schema.json.

skill.md начинается с frontmatter-блока (строгий подмножество YAML, без внешних зависимостей):

    ---
    name: repo-status
    version: 1.0.0
    description: Read-only сводка состояния репозитория через Capability Gateway
    author: drmAIcu
    capabilities: [repos.status, repos.log]
    ---

    # Инструкции для агента (markdown)...

Поддерживаются только плоские скаляры (key: value), inline-списки (key: [a, b]) и block-списки
скаляров (key: + строки "- item"). Capabilities \u2014 список gateway-capabilities <plugin>.<cap>,
которые скилл expose как <skill>.<cap>; вызов только через Gateway (R-038/R-039).
"""
import re
from dataclasses import dataclass, field

SKILL_FORMAT_VERSION = '1.0'

RP_SKILL_ID = re.compile(r'^[a-z][a-z0-9_-]*$')
RP_VERSION = re.compile(r'^\d+\.\d+\.\d+$')
# <namespace>.<cap>: namespace как plugin/skill id (допустим '-'), cap — как в agent gateway.
CAPABILITY_ID_RE = re.compile(r'^[a-z][a-z0-9_-]*\.[a-z0-9_.]+$')

# SKILL-02 contract v2 (R-074, lane12, issue #127): доп. ключи contract/access; capabilities —
# список строк (v1) И/ИЛИ mapping-entries {target, access} (v2, block-список).
FRONTMATTER_KEYS = ('name', 'version', 'description', 'author', 'contract', 'access', 'capabilities', 'gate')

CAP_ENTRY_KEYS = ('target', 'access')

# Исполняемые гейты (gate:) — map-entries вида `- scope: [...]` / `- checks: [...]` / `- ci: frontend`.
GATE_ENTRY_KEYS = ('scope', 'checks', 'ci')
GATE_CI_MODES = ('docs-only', 'frontend', 'full', 'all')
RP_GATE_CHECK = re.compile(r'^[a-z][a-z0-9-]*$')
RP_GLOB = re.compile(r'^[A-Za-z0-9_./*?\[\]-]+$')

MAX_DESCRIPTION_LEN = 2000
MAX_AUTHOR_LEN = 200
MAX_CAPABILITIES = 32

_KV_RE = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*):(.*)$')


def _parse_inline_list(rest):
    """'[a, b]' -> ['a','b']; иначе None."""
    if rest.startswith('[') and rest.endswith(']'):
        inner = rest[1:-1].strip()
        return [v.strip().strip('"\'') for v in inner.split(',')] if inner else []
    return None


def parse_frontmatter(text):
    """-> (meta|None, body, errors:list[str]). Строгий парсер frontmatter; не бросает исключений."""
    errors = []
    if not isinstance(text, str) or not text:
        return None, '', ['skill.md is empty']
    lines = text.split('\n')
    if lines[0].strip() != '---':
        return None, text, ['skill.md must start with a "---" frontmatter delimiter line']
    meta = {}
    i = 1
    n = len(lines)
    closed = False
    while i < n:
        raw = lines[i]
        s = raw.strip()
        if s == '---':
            closed = True
            i += 1
            break
        if s == '':
            errors.append('frontmatter line %d: blank line' % (i + 1))
            i += 1
            continue
        if raw[0] in (' ', '\t'):
            errors.append('frontmatter line %d: unexpected indentation: %r' % (i + 1, raw))
            i += 1
            continue
        m = _KV_RE.match(raw)
        if not m:
            errors.append('frontmatter line %d: expected "key: value": %r' % (i + 1, raw))
            i += 1
            continue
        key, rest = m.group(1), m.group(2).strip()
        if key not in FRONTMATTER_KEYS:
            errors.append('frontmatter line %d: unknown key %r (allowed: %s)' % (i + 1, key, ', '.join(FRONTMATTER_KEYS)))
            i += 1
            continue
        if key in meta:
            errors.append('frontmatter line %d: duplicate key %r' % (i + 1, key))
            i += 1
            continue
        if rest.startswith('['):
            if not rest.endswith(']'):
                errors.append('frontmatter line %d: inline list not closed with "]": %r' % (i + 1, raw))
                i += 1
                continue
            inner = rest[1:-1].strip()
            vals = [v.strip().strip('"\'') for v in inner.split(',')] if inner else []
            if any(not v for v in vals):
                errors.append('frontmatter line %d: empty item in inline list: %r' % (i + 1, raw))
            meta[key] = vals
            i += 1
            continue
        if rest == '':
            vals = []
            cur_map = None
            allow_map = key in ('capabilities', 'gate')
            entry_keys = CAP_ENTRY_KEYS if key == 'capabilities' else (GATE_ENTRY_KEYS if key == 'gate' else ())
            j = i + 1
            while j < n:
                l2 = lines[j]
                s2 = l2.strip()
                if s2 == '':
                    j += 1
                    continue
                if s2 == '-':
                    vals.append('')
                    cur_map = None
                    j += 1
                    continue
                if s2.startswith('- '):
                    item = s2[2:].strip()
                    m2 = _KV_RE.match(item) if allow_map else None
                    if m2 and m2.group(1) in entry_keys:
                        v2 = m2.group(2).strip().strip('"\'')
                        lst = _parse_inline_list(v2)
                        cur_map = {m2.group(1): lst if lst is not None else v2}
                        vals.append(cur_map)
                    else:
                        cur_map = None
                        vals.append(item.strip('"\''))
                    j += 1
                    continue
                if l2[0] in (' ', '\t'):
                    m2 = _KV_RE.match(s2) if (allow_map and cur_map is not None) else None
                    if m2 and m2.group(1) in entry_keys and m2.group(1) not in cur_map:
                        v2 = m2.group(2).strip().strip('"\'')
                        lst = _parse_inline_list(v2)
                        cur_map[m2.group(1)] = lst if lst is not None else v2
                        j += 1
                        continue
                    errors.append('frontmatter line %d: unexpected indentation in list: %r' % (j + 1, l2))
                    j += 1
                    continue
                break
            if not vals:
                errors.append('frontmatter line %d: empty list for key %r' % (i + 1, key))
            elif any(not v for v in vals):
                errors.append('frontmatter line %d: empty item in list for key %r' % (i + 1, key))
            meta[key] = vals
            i = j
            continue
        meta[key] = rest.strip('"\'')
        i += 1
    if not closed:
        errors.append('frontmatter block is not closed with a "---" line')
        return None, text, errors
    body = '\n'.join(lines[i:])
    return meta, body, errors


def dump_frontmatter(meta):
    """Сериализация meta обратно в frontmatter-блок (для round-trip редактора)."""
    lines = ['---']
    for key in FRONTMATTER_KEYS:
        if key not in meta:
            continue
        v = meta[key]
        if isinstance(v, list):
            if v and all(isinstance(x, str) and ' ' not in x and ',' not in x for x in v):
                lines.append('%s: [%s]' % (key, ', '.join(v)))
            else:
                lines.append('%s:' % key)
                for item in v:
                    if isinstance(item, dict):
                        first = True
                        for k2, v2 in item.items():
                            v2s = ('[%s]' % ', '.join(str(x) for x in v2)) if isinstance(v2, list) else str(v2)
                            if first:
                                lines.append('  - %s: %s' % (k2, v2s))
                                first = False
                            else:
                                lines.append('    %s: %s' % (k2, v2s))
                    else:
                        lines.append('  - %s' % item)
        else:
            lines.append('%s: %s' % (key, v))
    lines.append('---')
    return '\n'.join(lines)


def validate_gate(gate):
    """
    Валидация секции gate: -> errors:list[str]. Fail-closed: невалидный gate роняет скилл при load.

    gate — block-список map-entries: scope (непустой список glob), checks (непустой список id),
    ci (опционально, один из GATE_CI_MODES).
    """
    errors = []
    if not isinstance(gate, list) or not gate:
        return ['gate must be a non-empty list of entries (scope/checks/ci)']
    for idx, entry in enumerate(gate):
        if not isinstance(entry, dict):
            errors.append('gate entry %d: must be a mapping (scope/checks/ci)' % idx)
            continue
        for k in entry:
            if k not in GATE_ENTRY_KEYS:
                errors.append('gate entry %d: unknown key %r (allowed: %s)' % (idx, k, ', '.join(GATE_ENTRY_KEYS)))
        scope = entry.get('scope')
        if not isinstance(scope, list) or not scope or not all(isinstance(s, str) and RP_GLOB.match(s) for s in scope):
            errors.append('gate entry %d: scope must be a non-empty list of glob patterns' % idx)
        checks = entry.get('checks')
        if not isinstance(checks, list) or not checks or not all(isinstance(c, str) and RP_GATE_CHECK.match(c) for c in checks):
            errors.append('gate entry %d: checks must be a non-empty list of check ids ([a-z0-9-]+)' % idx)
        ci = entry.get('ci')
        if ci is not None and (not isinstance(ci, str) or ci not in GATE_CI_MODES):
            errors.append('gate entry %d: ci must be one of %s' % (idx, ', '.join(GATE_CI_MODES)))
    return errors


def validate_meta(meta, dir_name=None):
    """Валидация frontmatter-полей -> errors:list[str]."""
    errors = []
    if not isinstance(meta, dict):
        return ['frontmatter must be a mapping']
    name = meta.get('name')
    if not isinstance(name, str) or not RP_SKILL_ID.match(name or ''):
        errors.append('invalid skill name: %r (expected [a-z][a-z0-9_-]*)' % (name,))
    elif dir_name and name != dir_name:
        errors.append('skill name %r does not match directory name %r' % (name, dir_name))
    version = meta.get('version')
    if not isinstance(version, str) or not RP_VERSION.match(version or ''):
        errors.append('invalid version (expected X.Y.Z): %r' % (version,))
    description = meta.get('description')
    if not isinstance(description, str) or not description.strip():
        errors.append('description is required and must be a non-empty string')
    elif len(description) > MAX_DESCRIPTION_LEN:
        errors.append('description exceeds %d chars' % MAX_DESCRIPTION_LEN)
    author = meta.get('author', '')
    if author is not None and (not isinstance(author, str) or len(author) > MAX_AUTHOR_LEN):
        errors.append('author must be a string of at most %d chars' % MAX_AUTHOR_LEN)
    caps = meta.get('capabilities')
    if not isinstance(caps, list) or not caps:
        errors.append('capabilities must be a non-empty list of gateway capability ids (<plugin>.<cap>)')
    else:
        if len(caps) > MAX_CAPABILITIES:
            errors.append('too many capabilities: %d (max %d)' % (len(caps), MAX_CAPABILITIES))
        seen = {}
        for t in caps:
            if not isinstance(t, str) or not CAPABILITY_ID_RE.match(t):
                errors.append('invalid capability target: %r (expected <plugin>.<cap>)' % (t,))
                continue
            if t in seen:
                errors.append('duplicate capability target: %r' % t)
                continue
            seen[t] = True
            cap_name = t.partition('.')[2]
            for other in seen:
                if other != t and other.partition('.')[2] == cap_name:
                    errors.append('capability name collision: %r and %r both map to <skill>.%s' % (other, t, cap_name))
    return errors


@dataclass
class SkillCapability:
    """Одна capability скилла: <skill>.<name> -> gateway target <plugin>.<cap>."""
    name: str
    target: str
    access: str = ''

    def public(self, skill_name):
        return {'id': '%s.%s' % (skill_name, self.name), 'name': self.name, 'target': self.target,
                'access': self.access or None}


@dataclass
class SkillRecord:
    name: str
    meta: dict = field(default_factory=dict)
    instructions: str = ''
    schema: dict = None
    capabilities: list = field(default_factory=list)
    path: str = ''
    sig: tuple = None
    errors: list = field(default_factory=list)
    files: dict = field(default_factory=dict)
    loaded_at: str = ''
    contract_version: str = SKILL_FORMAT_VERSION
    access: str = ''
    gate: list = field(default_factory=list)
    # R-076 (lane14): True, если навык попал в data/skills через импорт пакета (запись в index.json) —
    # тогда default access минимальный (READ), а не резолвится из permission level gateway.
    imported: bool = False

    @property
    def valid(self):
        return not self.errors

    def public(self, details=False):
        d = {
            'name': self.name,
            'version': self.meta.get('version', '') if isinstance(self.meta, dict) else '',
            'description': self.meta.get('description', '') if isinstance(self.meta, dict) else '',
            'author': self.meta.get('author', '') if isinstance(self.meta, dict) else '',
            'format_version': SKILL_FORMAT_VERSION,
            'contract_version': self.contract_version,
            'access': self.access or None,
            'gate': list(self.gate),
            'valid': self.valid,
            'errors': list(self.errors),
            'capabilities': [c.public(self.name) for c in self.capabilities],
            'files': dict(self.files),
            'loaded_at': self.loaded_at,
        }
        if details:
            d.update({'instructions': self.instructions, 'schema': self.schema, 'path': self.path})
        return d
