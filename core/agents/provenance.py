# -*- coding: utf-8 -*-
"""core.agents.provenance — R-057: provenance ответов council (кто предложил, какой вердикт).

sha256 промпта/вердикта (детерминированно, без хранения полного текста задачи в journal),
sanitized agent-ref {name, provider, model} (system prompt НЕ храним — не раздуваем),
vote-record и build_provenance() для `{verdict, votes, provenance}` из run_council.
"""
import hashlib

COUNCIL_CRITERIA = ['comparative_analysis', 'correctness', 'completeness', 'logic', 'practical_value']


def prompt_sha256(text):
    """sha256(utf-8) промпта/задачи — как в AI-03 (agent_engine._prompt_sha)."""
    return hashlib.sha256(str(text or '').encode('utf-8')).hexdigest()


def verdict_sha256(text):
    return hashlib.sha256(str(text or '').encode('utf-8')).hexdigest()


def agent_ref(agent):
    """{name, provider, model} из agent-dict (UI/конфиг); без system prompt."""
    a = agent if isinstance(agent, dict) else {}
    prov = str(a.get('provider') or 'ollama').lower()
    if prov == 'all':
        prov = 'ollama'
    return {
        'name': str(a.get('name') or 'Agent'),
        'provider': prov,
        'model': str(a.get('model') or ''),
    }


def vote_record(voter, choice_index, choice_name=None, raw=None):
    """Запись голоса агента: voter (agent-ref), choice_index (0-based | None), имя варианта."""
    v = agent_ref(voter) if isinstance(voter, dict) else {'name': str(voter or '?'), 'provider': '', 'model': ''}
    rec = {
        'voter': v,
        'choice_index': int(choice_index) if choice_index is not None else None,
        'choice_name': str(choice_name or ''),
    }
    if raw is not None:
        rec['raw_sha256'] = verdict_sha256(raw)
    return rec


def build_provenance(*, task, agents, rounds, votes, judge, winner_index, verdict,
                     mode='council', council='phase-d', router_decisions=None):
    """
    Итоговый provenance council-раунда:
    {mode, council, prompt_sha256, verdict_sha256, criteria, agents, rounds, votes, judge, winner_index}.
    """
    prov = {
        'mode': str(mode or 'council'),
        'council': str(council or 'phase-d'),
        'prompt_sha256': prompt_sha256(task),
        'verdict_sha256': verdict_sha256(verdict),
        'criteria': list(COUNCIL_CRITERIA),
        'agents': [dict(a) for a in (agents or [])],
        'rounds': [dict(r) for r in (rounds or [])],
        'votes': [dict(v) for v in (votes or [])],
        'judge': dict(judge) if judge else None,
        'winner_index': int(winner_index) if winner_index is not None else None,
    }
    if router_decisions:
        prov['router'] = [dict(d) for d in router_decisions]
    return prov
