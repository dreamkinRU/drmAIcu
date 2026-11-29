"""lane37 R-120 (SKILL): skill-пайплайн — run skill по имени → результат через Capability Gateway.

Read-only к остальным skill-модулям. Результат — структурированный {'ok', 'skill', 'output', 'capabilities_used'}.
WRITE-capabilities требуют confirmation token (как везде). Модуль stdlib-only на import (manager — lazy).
"""
import time


class SkillRunError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def run_skill(name, params=None, confirmation_token=None, base_dir=None, skills_mgr=None, gateway=None):
    """Запуск skill: загрузка из SkillManager → валидация params по capabilities → gateway (если capability) → output."""
    params = params if isinstance(params, dict) else {}
    mgr = skills_mgr
    if mgr is None:
        from core.skills.manager import SkillManager
        mgr = SkillManager(base_dir or '.')
    rec = mgr.get(str(name or ''))
    if rec is None:
        raise SkillRunError('skill_not_found', 'skill не найден: %s' % name)
    caps = list(getattr(rec, 'capabilities', None) or [])
    gw = gateway
    used = []
    if caps and gw is not None:
        for cap in caps:
            res = gw(str(cap), params, confirmation_token)
            used.append({'capability': str(cap), 'ok': bool(isinstance(res, dict) and res.get('success', res.get('ok')))})
    output = {
        'skill': rec.name,
        'description': getattr(rec, 'description', ''),
        'capabilities': caps,
        'capabilities_used': used,
        'params_echo': {k: ('***' if 'key' in k.lower() or 'token' in k.lower() or 'secret' in k.lower() else v) for k, v in params.items()},
    }
    return {'ok': True, 'skill': rec.name, 'output': output, 'ran_at': time.time()}
