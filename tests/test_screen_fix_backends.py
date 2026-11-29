# -*- coding: utf-8 -*-
"""R-164: POST /api/screen/fix-backends — авто-установка недостающих backend'ов захвата (mss/pillow/pyautogui)."""
import json

import api.routes_screen as rs


def test_fix_backends_installs_missing_and_reprobes(monkeypatch):
    states = [
        {'mss': False, 'pillow': True, 'pyautogui': False},
        {'mss': True, 'pillow': True, 'pyautogui': True},
    ]
    calls = {'n': 0}

    def fake_avail():
        s = states[min(calls['n'], len(states) - 1)]
        calls['n'] += 1
        return s

    monkeypatch.setattr(rs._capture, 'backends_available', fake_avail)

    installed = []

    class _P:
        returncode = 0
        stdout = 'Successfully installed'
        stderr = ''

    def fake_run(cmd, **kw):
        assert cmd[:3] == ['python', '-m', 'pip'] or cmd[1:3] == ['-m', 'pip']
        installed.append(cmd[-1])
        return _P()

    monkeypatch.setattr(rs.subprocess, 'run', fake_run)
    r = rs.s_screen_fix_backends(None)  # request=None: локальный guard пропускает, глобальный middleware — в main
    data = json.loads(r.body)
    assert data['success'] is True
    assert sorted(data['installed']) == ['mss', 'pyautogui']
    assert data['still_missing'] == []
    assert sorted(installed) == ['mss', 'pyautogui']


def test_fix_backends_already_ok(monkeypatch):
    monkeypatch.setattr(rs._capture, 'backends_available',
                        lambda: {'mss': True, 'pillow': True, 'pyautogui': True})

    def _boom(*a, **k):
        raise AssertionError('pip не должен вызываться')

    monkeypatch.setattr(rs.subprocess, 'run', _boom)
    r = rs.s_screen_fix_backends(None)
    data = json.loads(r.body)
    assert data['success'] is True and data['already_ok'] is True and data['installed'] == []


def test_fix_backends_pip_failure_reports_still_missing(monkeypatch):
    monkeypatch.setattr(rs._capture, 'backends_available',
                        lambda: {'mss': False, 'pillow': True, 'pyautogui': True})

    class _P:
        returncode = 1
        stdout = ''
        stderr = 'network error'

    monkeypatch.setattr(rs.subprocess, 'run', lambda cmd, **kw: _P())
    r = rs.s_screen_fix_backends(None)
    data = json.loads(r.body)
    assert data['success'] is False
    assert data['still_missing'] == ['mss']
    assert data['failed'] and data['failed'][0]['package'] == 'mss'
