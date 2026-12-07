# -*- coding: utf-8 -*-
"""Lane4 FAILOVER (issue #109, R-052/R-053): UI-wiring и docs-контракты (source-level, как tests/test_skills_ui.py).

FailoverTab.tsx + TabId 'failover' в types/index.ts + таб в App.tsx + кнопка в SideRail.tsx +
роутер в api/__init__.py (ALL_ROUTERS) + seed data/router/ + .gitignore runtime + docs/FAILOVER.md +
ROADMAP_CONSOLIDATED §5.2 R-052/R-053 DONE + §13 LANE4-FAILOVER + CHANGELOG append.
Запуск: python -m pytest tests/test_failover_ui.py -q
"""
import io
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return io.open(os.path.join(ROOT, rel), encoding='utf-8', newline='').read()


def test_failover_tab_component_contract():
    src = _read('src/components/tabs/FailoverTab.tsx')
    for token in ('/api/failover/status', '/api/failover/explain', '/api/failover/metrics', '/api/failover/journal',
                  '/api/failover/simulate', '/api/failover/paid-consent', '/api/failover/reset-breakers',
                  'quota 429', 'ADR-12'):
        assert token in src, f'FailoverTab.tsx: нет {token!r}'


def test_app_registers_failover_tab_and_type():
    app = _read('src/App.tsx')
    assert "activeTab === 'failover'" in app and 'FailoverTab' in app
    types = _read('src/types/index.ts')
    assert "| 'failover'" in types
    for t in ('FailoverStatusResponse', 'FailoverExplainResponse', 'FailoverRunResponse', 'FailoverJournalEntry', 'FailoverTier'):
        assert t in types, f'types/index.ts: нет {t}'
    rail = _read('src/components/layout/SideRail.tsx')
    assert "{ id: 'failover'" in rail


def test_failover_router_in_all_routers():
    init = _read('api/__init__.py')
    assert 'routes_failover' in init and 'failover_router' in init
    assert 'failover_router' in init.split('ALL_ROUTERS = ')[1]
    main = _read('main.py')
    assert 'ALL_ROUTERS' in main


def test_seed_router_data_and_gitignore():
    gi = _read('.gitignore')
    for line in ('data/router/config.json', 'data/router/consent.json', 'data/router/journal.jsonl', 'data/router/keys/'):
        assert line in gi, f'.gitignore: нет {line}'
    assert os.path.isfile(os.path.join(ROOT, 'data/router/providers.json'))
    assert os.path.isfile(os.path.join(ROOT, 'data/router/README.md'))
    cat = json.loads(_read('data/router/providers.json'))
    assert cat['schema_version'] == 1 and isinstance(cat['providers'], dict)
    tiers = {pid: p.get('tier') for pid, p in cat['providers'].items()}
    assert tiers['ollama'] == 'local' and tiers['groq'] == 'cloud'
    readme = _read('data/router/README.md')
    assert readme.split('\n', 1)[0].startswith('# ')
    assert '429' in readme


def test_failover_doc_present():
    doc = _read('docs/FAILOVER.md')
    assert doc.split('\n', 1)[0].startswith('# ')
    assert doc.endswith('\n')
    for token in ('R-052', 'R-053', '429', 'ADR-12', 'cooldown', 'max_hops', 'local → cloud free → cloud paid',
                  '/api/failover/explain', 'validate_url', 'core/router/failover.py', 'core/router/triggers.py',
                  'paid', 'consent', 'journal', 'FailoverTab'):
        assert token in doc, f'docs/FAILOVER.md: нет {token!r}'


def test_roadmap_consolidated_marks_r052_r053_done_and_journal_row():
    # выполненные фазы вынесены в ROADMAP_ARCHIVE.md (v3.19.21); §13 журнал — в ROADMAP_CONSOLIDATED
    text = _read('docs/ROADMAP_ARCHIVE.md')
    for rid in ('R-052', 'R-053'):
        row = next((ln for ln in text.split('\n') if ln.startswith(f'#### {rid} ')), '')
        assert row, f'нет строки {rid} в архиве §5.2'
        assert 'DONE (lane4 FAILOVER, issue #109)' in row, f'{rid} не DONE: {row[:120]}'
    text = _read('docs/ROADMAP_JOURNAL.md')  # P4 cutover: журнал (бывший §13) — в ROADMAP_JOURNAL.md
    assert '| LANE4-FAILOVER |' in text, '§13: нет строки LANE4-FAILOVER'
    lane_row = next(l for l in text.split('\n') if l.startswith('| LANE4-FAILOVER |'))
    assert 'DONE' in lane_row and 'issue #109' in lane_row.lower(), 'journal: LANE4-FAILOVER not DONE'


def test_changelog_has_lane4_section_crlf():
    raw = io.open(os.path.join(ROOT, 'docs', 'CHANGELOG.md'), encoding='utf-8', newline='').read()
    assert '\r\n' in raw and raw.count('\r\n') >= raw.count('\n') - 1, 'CHANGELOG должен остаться CRLF'
    assert 'Lane4 FAILOVER' in raw and 'issue #109' in raw and 'v3.19.18' in raw
    assert 'R-052/R-053' in raw and 'quota 429' in raw


def test_router_package_contracts():
    pkg = _read('core/router/__init__.py')
    for name in ('ROUTER_DIR', 'CONFIG_PATH', 'CONSENT_PATH', 'JOURNAL_PATH', 'CATALOG_PATH'):
        assert name in pkg, f'core/router/__init__.py: нет {name}'
    trig = _read('core/router/triggers.py')
    assert "QUOTA_429 = 'quota_429'" in trig and 'SWITCH_TRIGGERS' in trig and 'QUOTA_429' in trig.split('SWITCH_TRIGGERS')[1].split('\n')[0]
    assert 'def classify_error' in trig and 'def should_switch' in trig and 'def parse_rate_limit_headers' in trig
    fo = _read('core/router/failover.py')
    for token in ('class FailoverRouter', 'class CircuitBreaker', 'def run(', 'def explain(', 'def build_chain(',
                  'TIER_CLOUD_PAID', 'def set_consent', 'def journal_append', 'def resolve_api_key', 'validate_url'):
        assert token in fo, f'core/router/failover.py: нет {token!r}'
    routes = _read('api/routes_failover.py')
    for ep in ('/api/failover/status', '/api/failover/explain', '/api/failover/metrics', '/api/failover/journal',
               '/api/failover/simulate', '/api/failover/run', '/api/failover/paid-consent', '/api/failover/reset-breakers'):
        assert ep in routes, f'routes_failover.py: нет {ep}'
