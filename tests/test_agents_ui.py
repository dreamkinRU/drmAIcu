# -*- coding: utf-8 -*-
"""Lane6 COUNCIL (issue #117, R-057/R-059): UI-wiring и docs-контракты (source-level, как tests/test_failover_ui.py).

AgentsTab.tsx расширен поверх AI-03: council Phase D (POST /api/agents/council, SSE) + Event Bus trace
(GET /api/agents/events) + раунды/голоса в provenance RunsPanel. api/routes_agents.py: новые эндпоинты.
.gitignore (data/agents runtime) + data/agents/README.md + docs/AGENTS_COUNCIL.md +
ROADMAP_CONSOLIDATED §6 R-057/R-059 DONE + §13 LANE6-COUNCIL + CHANGELOG (CRLF, append).

Запуск: python -m pytest tests/test_agents_ui.py -q
"""
import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return io.open(os.path.join(ROOT, rel), encoding='utf-8', newline='').read()


def test_agents_tab_extends_ai03_with_council_and_events():
    src = _read('src/components/tabs/AgentsTab.tsx')
    for token in ('/api/agents/council', '/api/agents/events', 'CouncilDPanel', 'EventsPanel',
                  'R-057', 'R-059', 'council === \'phase-d\'', 'runCouncilD'):
        assert token in src, f'AgentsTab.tsx: нет {token!r}'


def test_routes_agents_has_council_and_events_endpoints():
    src = _read('api/routes_agents.py')
    for token in ("@router.post('/api/agents/council')",
                  "@router.get('/api/agents/events')",
                  "@router.get('/api/agents/events/stream')",
                  'agents_stream_council', 'get_bus', 'core.agents'):
        assert token in src, f'api/routes_agents.py: нет {token!r}'
    assert "@router.post('/api/task/council')" in src, 'AI-03 council endpoint не должен быть удалён'


def test_core_agents_package_contract():
    init = _read('core/agents/__init__.py')
    assert 'run_council' in init and 'EventBus' in init and 'AGENTS_DIR' in init
    council = _read('core/agents/council.py')
    assert 'def run_council(task, agents, judge_model=None' in council
    assert 'def stream_council' in council
    events = _read('core/agents/events.py')
    for ev in ('plan.created', 'step.started', 'tool.call', 'tool.result', 'file.diff',
               'screen.snapshot', 'router.switch', 'quota.warning', 'confirm.request', 'error', 'done'):
        assert f"'{ev}'" in events, f'events.py: нет события {ev!r}'
    assert 'def emit(self, event, payload=None' in events
    prov = _read('core/agents/provenance.py')
    assert 'prompt_sha256' in prov and 'build_provenance' in prov


def test_gitignore_and_seed_data_agents():
    gi = _read('.gitignore')
    assert 'data/agents/events.jsonl' in gi and 'data/agents/*.tmp' in gi
    readme = _read('data/agents/README.md')
    assert readme.split('\n', 1)[0].startswith('# ')
    assert 'events.jsonl' in readme and 'R-057' in readme and 'R-059' in readme
    assert readme.endswith('\n')


def test_agents_council_doc():
    doc = _read('docs/AGENTS_COUNCIL.md')
    assert doc.split('\n', 1)[0].startswith('# ')
    assert doc.endswith('\n')
    for token in ('run_council', 'EventBus', 'emit(event, payload', 'data/agents/events.jsonl',
                  '/api/agents/council', '/api/agents/events', 'plan.created', 'quota.warning',
                  'ADR-12', 'R-057', 'R-059', 'provenance'):
        assert token in doc, f'AGENTS_COUNCIL.md: нет {token!r}'


def test_roadmap_r057_r059_done_and_journal_row():
    text = _read('docs/ROADMAP_CONSOLIDATED.md')
    for rid in ('R-057', 'R-059'):
        header = next((ln for ln in text.split('\n') if ln.startswith(f'#### {rid} ')), '')
        assert header, f'нет заголовка {rid}'
        assert 'DONE' in header and 'lane6' in header, f'{rid}: {header[:120]}'
    assert '| LANE6-COUNCIL |' in text, '§13: нет строки LANE6-COUNCIL'
    # R-058/R-060/R-061 тронуты быть не должны
    for rid in ('R-058', 'R-060', 'R-061'):
        header = next((ln for ln in text.split('\n') if ln.startswith(f'#### {rid} ')), '')
        assert header and 'PROPOSED' in header, f'{rid} не должен менять статус: {header[:120]}'


def test_changelog_append_crlf():
    raw = _read('docs/CHANGELOG.md')
    assert '\r\n' in raw and raw.count('\r\n') >= raw.count('\n') - 1, 'CHANGELOG должен остаться CRLF'
    assert 'Lane6 COUNCIL' in raw and 'R-057' in raw and 'R-059' in raw
    assert 'vibe/lane6-council' in raw
