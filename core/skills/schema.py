# -*- coding: utf-8 -*-
"""core.skills.schema \u2014 SKILL-01 (R-038): валидация tool.schema.json при load и params при exec.

Stdlib-only подмножество JSON Schema (как в agent_engine.validate_params, плюс integer и
minLength/maxLength для строк): type/required/enum/properties/items/minimum/maximum/
minItems/maxItems/minLength/maxLength. Никаких внешних зависимостей \u2014 skill-слой не тянет jsonschema.
"""

SCHEMA_TYPES = {'object', 'array', 'string', 'number', 'integer', 'boolean'}
SCHEMA_PROP_KEYS = {
    'type', 'enum', 'required', 'properties', 'items',
    'minimum', 'maximum', 'minItems', 'maxItems', 'minLength', 'maxLength',
    'description', 'title', 'default', 'additionalProperties',
}


def _check_spec(spec, path, errors, depth=0):
    if not isinstance(spec, dict):
        errors.append('%s must be an object' % path)
        return
    unknown = sorted(set(spec) - SCHEMA_PROP_KEYS)
    if unknown:
        errors.append('%s: unknown schema keys: %s' % (path, ', '.join(unknown)))
    t = spec.get('type')
    if t is not None and t not in SCHEMA_TYPES:
        errors.append('%s: unsupported type %r (allowed: %s)' % (path, t, ', '.join(sorted(SCHEMA_TYPES))))
    if 'enum' in spec and not isinstance(spec['enum'], list):
        errors.append('%s: enum must be a list' % path)
    for bound in ('minimum', 'maximum'):
        if bound in spec and not isinstance(spec[bound], (int, float)):
            errors.append('%s: %s must be a number' % (path, bound))
    for bound in ('minItems', 'maxItems', 'minLength', 'maxLength'):
        if bound in spec and (not isinstance(spec[bound], int) or isinstance(spec[bound], bool) or spec[bound] < 0):
            errors.append('%s: %s must be a non-negative integer' % (path, bound))
    props = spec.get('properties')
    if props is not None:
        if not isinstance(props, dict):
            errors.append('%s: properties must be an object' % path)
        elif depth < 3:
            for k, sub in props.items():
                _check_spec(sub, '%s.properties.%s' % (path, k), errors, depth + 1)
    items = spec.get('items')
    if items is not None and depth < 3:
        _check_spec(items, '%s.items' % path, errors, depth + 1)


def validate_schema(schema):
    """Валидация самого tool.schema.json при load -> errors:list[str]."""
    errors = []
    if not isinstance(schema, dict):
        return ['tool.schema.json must be a JSON object']
    if schema.get('type') != 'object':
        errors.append('tool.schema.json root "type" must be "object" (params of a skill tool)')
    unknown = sorted(set(schema) - SCHEMA_PROP_KEYS)
    if unknown:
        errors.append('tool.schema.json: unknown root keys: %s' % ', '.join(unknown))
    req = schema.get('required')
    if req is not None:
        if not isinstance(req, list) or any(not isinstance(r, str) for r in req):
            errors.append('tool.schema.json: "required" must be a list of strings')
        else:
            props = schema.get('properties') or {}
            if isinstance(props, dict):
                for r in req:
                    if r not in props:
                        errors.append('tool.schema.json: required param %r is not declared in properties' % r)
    _check_spec({'type': 'object', 'properties': schema.get('properties') or {}}, 'properties', errors)
    items = schema.get('items')
    if items is not None:
        _check_spec(items, 'items', errors)
    return errors


def _type_ok(t, v):
    if t == 'string':
        return isinstance(v, str)
    if t == 'number':
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == 'integer':
        return isinstance(v, int) and not isinstance(v, bool)
    if t == 'boolean':
        return isinstance(v, bool)
    if t == 'array':
        return isinstance(v, list)
    if t == 'object':
        return isinstance(v, dict)
    return True


def validate_params(schema, params):
    """Валидация params по schema (subset JSON Schema) -> errors:list[str]."""
    errors = []
    if schema is None:
        return errors
    if not isinstance(params, dict):
        return ['params must be an object']
    props = schema.get('properties') or {}
    for req in schema.get('required') or []:
        if req not in params:
            errors.append('missing required param: %s' % req)
    for key, spec in props.items():
        if key not in params or not isinstance(spec, dict):
            continue
        v = params[key]
        t = spec.get('type')
        if t and not _type_ok(t, v):
            errors.append('param %r must be of type %s' % (key, t))
            continue
        if 'enum' in spec and v not in spec['enum']:
            errors.append('param %r must be one of %r' % (key, spec['enum']))
        if t in ('number', 'integer') and isinstance(v, (int, float)) and not isinstance(v, bool):
            if 'minimum' in spec and v < spec['minimum']:
                errors.append('param %r must be >= %s' % (key, spec['minimum']))
            if 'maximum' in spec and v > spec['maximum']:
                errors.append('param %r must be <= %s' % (key, spec['maximum']))
        if t == 'string' and isinstance(v, str):
            if 'minLength' in spec and len(v) < spec['minLength']:
                errors.append('param %r must have at least %d chars' % (key, spec['minLength']))
            if 'maxLength' in spec and len(v) > spec['maxLength']:
                errors.append('param %r must have at most %d chars' % (key, spec['maxLength']))
        if t == 'array' and isinstance(v, list):
            if 'minItems' in spec and len(v) < spec['minItems']:
                errors.append('param %r must have at least %d items' % (key, spec['minItems']))
            if 'maxItems' in spec and len(v) > spec['maxItems']:
                errors.append('param %r must have at most %d items' % (key, spec['maxItems']))
            it = (spec.get('items') or {}).get('type') if isinstance(spec.get('items'), dict) else None
            for i, el in enumerate(v):
                if it and not _type_ok(it, el):
                    errors.append('param %r[%d] must be of type %s' % (key, i, it))
    return errors
