# -*- coding: utf-8 -*-
"""Lane5 SANDBOX (issue #116, R-060/R-061): UI-wiring и docs-контракты (source-level, как tests/test_failover_ui.py).

SandboxTab.tsx + TabId 'sandbox' в types/index.ts + таб в App.tsx + кнопка в SideRail.tsx +
роутер в api/__init__.py (ALL_ROUTERS) + seed data/sandbox/README + .gitignore runtime + docs/SANDBOX.md +
core/sandbox/** контракты + worker_process/permissions интеграция + ROADMAP_CONSOLIDATED §6 R-060/R-061 DONE + §13 LANE5-SANDBOX +
CHANGELOG append (CRLF).

Запуск: python -m pytest tests/test_sandbox_ui.py -q
"""
import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return io.open(os.path.join(ROOT, rel), encoding='utf-8', newline='').read()


def test_sandbox_tab_component_contract():
    src = _read('src/components/tabs/SandboxTab.tsx')
    for token in ('/api/sandbox/status', '/api/sandbox/policy', '/api/sandbox/violations', '/api/sandbox/metrics',
                  '/api/sandbox/verify', '/api/sandbox/check', '/api/sandbox/policy/allow',
                  'sandbox_violations_blocked', 'R-060/R-061', 'confirmation'):
        assert token in src, f'SandboxTab.tsx: нет {token!r}'


def test_app_registers_sandbox_tab_and_types():
    app = _read('src/App.tsx')
    assert "activeTab === 'sandbox'" in app and 'SandboxTab' in app
    types = _read('src/types/index.ts')
    assert "| 'sandbox'" in types
    for t in ('SandboxStatusResponse', 'SandboxPolicyData', 'SandboxViolation', 'SandboxVerifyResult',
              'SandboxCheckResponse', 'SandboxAllowResponse', 'SandboxRuntimeInfo'):
        assert t in types, f'types/index.ts: нет {t}'
    rail = _read('src/components/layout/SideRail.tsx')
    assert "{ id: 'sandbox'" in rail


def test_sandbox_router_in_all_routers():
    init = _read('api/__init__.py')
    assert 'routes_sandbox' in init and 'sandbox_router' in init
    assert 'sandbox_router' in init.split('ALL_ROUTERS = ')[1]
    main = _read('main.py')
    assert 'ALL_ROUTERS' in main


def test_seed_sandbox_data_and_gitignore():
    gi = _read('.gitignore')
    for line in ('data/sandbox/policy.json', 'data/sandbox/violations.jsonl', 'data/sandbox/config.json'):
        assert line in gi, f'.gitignore: нет {line}'
    readme = _read('data/sandbox/README.md')
    assert readme.split('\n', 1)[0].startswith('# ')
    assert 'R-060' in readme and 'R-061' in readme and 'verify_package' in readme


def test_sandbox_core_contracts():
    pkg = _read('core/sandbox/__init__.py')
    for token in ('def verify_package(path', 'def check_runtime()', 'def build_launch_spec(',
                  'def prepare_worker_launch(', 'SandboxBlocked',
                  'SANDBOX_DIR', 'POLICY_PATH', 'VIOLATIONS_PATH', 'fail closed',
                  "{'ok': False, 'reason': '', 'signer': '', 'hash': ''}"):
        assert token in pkg, f'core/sandbox/__init__.py: нет {token!r}'
    pol = _read('core/sandbox/policy.py')
    for token in ('class SandboxPolicy', 'def allows_network', 'def allows_path', 'def load_policy', 'trusted_signers'):
        assert token in pol, f'policy.py: нет {token!r}'
    viol = _read('core/sandbox/violations.py')
    assert 'def record_violation' in viol and 'sandbox_violations_blocked' in viol and 'def violations_read' in viol
    win = _read('core/sandbox/windows.py')
    for token in ('AppContainer', 'CreateAppContainerToken', 'CreateProcessWithTokenW', 'restricted_token',
                  'def check_runtime', 'def build_launch_spec', 'def launch('):
        assert token in win, f'windows.py: нет {token!r}'
    lnx = _read('core/sandbox/linux.py')
    for token in ('CLONE_NEWUSER', 'CLONE_NEWNET', 'PR_SET_SECCOMP', 'SECCOMP_RET_KILL_PROCESS', 'def build_seccomp_filter',
                  'def make_preexec', 'def check_runtime', 'unshare'):
        assert token in lnx, f'linux.py: нет {token!r}'
    routes = _read('api/routes_sandbox.py')
    for ep in ('/api/sandbox/status', '/api/sandbox/policy', '/api/sandbox/violations', '/api/sandbox/metrics',
               '/api/sandbox/verify', '/api/sandbox/check', '/api/sandbox/policy/allow'):
        assert ep in routes, f'routes_sandbox.py: нет {ep}'
    assert 'sandbox_violations_blocked' in routes and 'check_local_browser_request' in routes


def test_worker_process_and_permissions_integration():
    wp = _read('core/plugins/worker_process.py')
    assert 'prepare_worker_launch' in wp and 'sandbox_launch' in wp, 'worker_process.py: нет интеграции core.sandbox'
    pm = _read('core/plugins/permissions.py')
    assert 'sandbox_allowlist' in pm and 'sandbox.net.' in pm and 'sandbox.fs.' in pm


def test_sandbox_doc_present():
    doc = _read('docs/SANDBOX.md')
    assert doc.split('\n', 1)[0].startswith('# ')
    assert doc.endswith('\n')
    for token in ('R-060', 'R-061', 'AppContainer', 'restricted token', 'namespaces', 'seccomp',
                  'verify_package', 'SandboxPolicy', 'check_runtime', 'sandbox_violations_blocked',
                  '/api/sandbox/status', '/api/sandbox/verify', '/api/sandbox/check', '/api/sandbox/policy/allow',
                  'data/sandbox/', 'SandboxTab', 'fail closed', 'SEC-01', 'lane8', 'worker_process',
                  '{ok: bool, reason: str, signer: str, hash: str}'):
        assert token in doc, f'docs/SANDBOX.md: нет {token!r}'


def test_roadmap_consolidated_marks_r060_r061_done_and_journal_row():
    # выполненное (Phase D) — в ROADMAP_ARCHIVE.md; журнал (бывший §13) — в ROADMAP_JOURNAL.md (P4 cutover)
    text = _read('docs/ROADMAP_ARCHIVE.md')
    for rid in ('R-060', 'R-061'):
        row = next((ln for ln in text.split('\n') if ln.startswith(f'#### {rid} ')), '')
        assert row, f'нет строки {rid} в архиве §6'
        assert 'DONE (lane5 SANDBOX, issue #116)' in row, f'{rid} не DONE: {row[:120]}'
    text = _read('docs/ROADMAP_JOURNAL.md')
    assert '| LANE5-SANDBOX |' in text, 'journal: нет строки LANE5-SANDBOX'


def test_changelog_has_lane5_section_crlf():
    raw = io.open(os.path.join(ROOT, 'docs', 'CHANGELOG.md'), encoding='utf-8', newline='').read()
    assert '\r\n' in raw and raw.count('\r\n') >= raw.count('\n') - 1, 'CHANGELOG должен остаться CRLF'
    assert 'Lane5 SANDBOX' in raw and 'issue #116' in raw
    assert 'R-060/R-061' in raw and 'sandbox_violations_blocked' in raw
