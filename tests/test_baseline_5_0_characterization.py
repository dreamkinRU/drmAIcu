# -*- coding: utf-8 -*-
"""5.0.0 Stage 0 (baseline): characterization tests.

Фиксируют ТЕКУЩЕЕ поведение ключевых модулей до начала декомпозиции ядра
(Этап 3). Если после рефакторинга эти тесты падают — поведение изменилось,
и это должно быть осознанным решением, а не регрессией.

Запуск: python -m pytest tests/test_baseline_5_0_characterization.py -q
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import pytest  # noqa: E402

import agent_engine  # noqa: E402
import patch_engine  # noqa: E402
import version  # noqa: E402


class TestVersionSingleSource:
    def test_version_format(self):
        assert isinstance(version.VERSION, str)
        parts = version.VERSION.split('.')
        assert len(parts) == 3
        assert all(p.isdigit() for p in parts)


class TestValidateParams:
    """validate_params возвращает СПИСОК ошибок; пустой список = валидация пройдена."""

    def test_valid_params_pass(self):
        schema = {'type': 'object', 'properties': {'task': {'type': 'string'}}}
        assert agent_engine.validate_params(schema, {'task': 'x'}) == []

    def test_wrong_type_rejected(self):
        schema = {'type': 'object', 'properties': {'task': {'type': 'string'}}}
        errors = agent_engine.validate_params(schema, {'task': 123})
        assert errors and 'task' in errors[0]

    def test_non_dict_params_rejected(self):
        errors = agent_engine.validate_params({'type': 'object'}, ['not', 'a', 'dict'])
        assert errors and 'object' in errors[0]


class TestCapabilityGatewayDenyByDefault:
    """deny-by-default: неизвестная capability отклоняется без исключения."""

    def test_unknown_capability_denied(self):
        gw = agent_engine.CapabilityGateway()
        result = gw.execute('definitely.unknown.capability', {})
        assert result['success'] is False
        assert result['code'] == 'unknown_capability'

    def test_gateway_error_is_exception(self):
        assert issubclass(agent_engine.GatewayError, Exception)


class TestProviderProtocolMeta:
    def test_meta_present_for_known_providers(self):
        meta = agent_engine.PROVIDER_PROTOCOL_META
        for key in ('ollama', 'openrouter'):
            assert key in meta

    def test_meta_has_protocol_fields(self):
        for key, m in agent_engine.PROVIDER_PROTOCOL_META.items():
            assert 'protocol' in m or 'kind' in m, key


class TestPatchEngineSafety:
    """safe_path(rel) -> абсолютный путь внутри репо или None для traversal."""

    def test_safe_path_blocks_traversal(self):
        assert patch_engine.safe_path('../outside.txt') is None
        assert patch_engine.safe_path('/etc/passwd') is None

    def test_safe_path_allows_inside(self):
        p = patch_engine.safe_path('sub/file.txt')
        assert p is not None
        assert os.path.isabs(p)
        assert p.endswith(os.path.join('sub', 'file.txt'))

    def test_sha_known_vector(self):
        # SHA-256('hello') — известный вектор, фиксирует алгоритм
        assert patch_engine.sha('hello') == (
            '2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824'
        )
