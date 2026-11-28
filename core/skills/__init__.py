# -*- coding: utf-8 -*-
"""core.skills \u2014 Lane3 SKILL Phase B (R-038..R-041, issue #100): markdown-first skills.

SKILL-01 (R-038): формат = data/skills/<name>/skill.md (frontmatter + инструкции) + tool.schema.json;
schema validation при load; Python-плагины \u2014 отдельным слоем (ADR-11), скиллы не исполняют код.
SKILL-02 (R-039): loader & cache, hot-reload; capabilities <skill>.<cap> вызываются только через
Capability Gateway (core/plugins, R-018), без прямых side-effects.
"""
from .manager import SkillManager, get_skill_manager, set_skill_manager
from .models import SKILL_FORMAT_VERSION, SkillCapability, SkillRecord, parse_frontmatter
from .schema import validate_params, validate_schema

__all__ = [
    'SkillManager', 'get_skill_manager', 'set_skill_manager',
    'SKILL_FORMAT_VERSION', 'SkillCapability', 'SkillRecord', 'parse_frontmatter',
    'validate_params', 'validate_schema',
]
