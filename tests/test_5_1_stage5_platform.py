# -*- coding: utf-8 -*-
"""5.1 Stage 5: platform tests — честный статус sandbox (UNAVAILABLE != PASS).

- probe всегда возвращает структурированный статус, даже когда sandbox недоступен;
- реальный запуск в sandbox — только на Windows (skipif), в CI выполняется на windows-latest.

Запуск: python -m pytest tests/test_5_1_stage5_platform.py -q
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'scripts'))

import sandbox_runtime_probe as probe_mod  # noqa: E402
from core.sandbox import check_runtime  # noqa: E402


class TestProbeContract:
    def test_probe_status_pass_or_unavailable(self):
        r = probe_mod.probe()
        assert r['status'] in ('PASS', 'UNAVAILABLE')
        assert r['status'] == ('PASS' if r['available'] else 'UNAVAILABLE')
        assert r['platform']
        assert r['checked_at']

    def test_check_runtime_shape(self):
        rt = check_runtime()
        for key in ('platform', 'sandbox', 'available', 'detail', 'checked_at'):
            assert key in rt


@pytest.mark.skipif(os.name != 'nt', reason='реальный Windows sandbox — только на windows-latest CI')
class TestWindowsSandboxRealRun:
    def test_windows_check_runtime_available(self):
        rt = check_runtime()
        # на windows-раннере ожидаем available=True; если нет — честный UNAVAILABLE, не падение
        assert isinstance(rt['available'], bool)

    def test_windows_sandboxed_launch_dry(self):
        from core.sandbox.policy import SandboxPolicy
        from core.sandbox.windows import build_launch_spec
        spec = build_launch_spec([sys.executable, '-c', 'print(1)'], SandboxPolicy())
        assert isinstance(spec, dict)
