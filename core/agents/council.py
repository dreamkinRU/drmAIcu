# -*- coding: utf-8 -*-
"""core.agents.council — R-057 (AGENT-01): multi-agent council поверх AI-03 (R-020).

`run_council(task, agents, judge_model=None) -> {verdict, votes, provenance}` (lane7 konsumит).
`stream_council(...)` — async generator SSE-событий (api/routes_agents.py).

Схема (local-first): council-раунды (ответы + голосование) — на small локальной модели,
выбранной через `core/router` matrix lookup (read-only, ADR-12); финальный вердикт
judge — на large (judge_model: 'provider/model' | dict | None -> default large).
Provenance: prompt_sha256, кто/какая модель в каждом раунде, голоса, judge, winner, verdict_sha256.

Все LLM-вызовы — через query_fn(candidate, messages, timeout) -> str (в API — agent_engine._query_model);
в тестах — deterministic fixtures (моки LLM). Event Bus — bus.emit(...), по умолчанию get_bus().
"""
import asyncio
import re
import time

from .events import get_bus
from .provenance import (COUNCIL_CRITERIA, agent_ref, build_provenance, prompt_sha256,
                         verdict_sha256, vote_record)

DEFAULT_ROUNDS = 2
MAX_ROUNDS = 4
DEFAULT_TASK_KIND = 'reasoning'
DEFAULT_AGENT_SYSTEM = (
    'You are a helpful AI assistant and expert engineer. Answer clearly and concisely in the user\'s language.'
)
FALLBACK_ROUND_MODEL = {'provider': 'ollama', 'model': 'qwen2.5-coder:1.5b'}
DEFAULT_JUDGE = {'name': 'Ollama: Qwen 14B (judge)', 'provider': 'ollama', 'model': 'qwen2.5-coder:14b'}

MAX_VARIANT_CHARS = 4000
MAX_ROUND_CTX_CHARS = 6000


def _default_router_lookup(task):
    """core/router matrix lookup — read-only (ADR-12, local-first); lazy import."""
    from core.router import matrix as _matrix
    return _matrix.lookup(task if isinstance(task, dict) else {'kind': 'chat'})


def _parse_choice(text, n):
    """Парсинг 'Вариант #N' / 'Agent #N' / 'вариант N' -> 0-based индекс | None (как AI-03 _parse_judge_winner)."""
    t = str(text or '')
    m = re.search(r'#\s*(\d+)', t) or re.search(
        r'(?i)(?:agent|вариант|variant|ответ|response)\b[^0-9\n]{0,24}?(\d+)', t)
    if not m:
        return None
    k = int(m.group(1))
    if 1 <= k <= n:
        return k - 1
    return None


def _resolve_round_model(router_lookup, task_kind, context_tokens):
    """Small модель для council-раундов через core/router (read-only); fallback — локальная small."""
    lookup = router_lookup or _default_router_lookup
    decision = {}
    try:
        decision = lookup({'kind': task_kind, 'context_tokens': int(context_tokens or 0)}) or {}
    except Exception:
        decision = {}
    provider = str(decision.get('provider') or '') or FALLBACK_ROUND_MODEL['provider']
    model = str(decision.get('model') or '') or FALLBACK_ROUND_MODEL['model']
    return {
        'provider': provider,
        'model': model,
        'reason': str(decision.get('reason') or 'fallback: matrix empty/no candidate'),
        'latency_ms': decision.get('latency_ms'),
    }


def _resolve_judge(judge_model):
    """judge_model: None | 'provider/model' | dict -> {name, provider, model} (large)."""
    if judge_model is None:
        return dict(DEFAULT_JUDGE)
    if isinstance(judge_model, str):
        s = judge_model.strip()
        if '/' in s:
            prov, model = s.split('/', 1)
        else:
            prov, model = 'ollama', s
        return {'name': '%s/%s (judge)' % (prov.strip() or 'ollama', model.strip()),
                'provider': (prov.strip() or 'ollama').lower(), 'model': model.strip()}
    ref = agent_ref(judge_model)
    ref['name'] = str(judge_model.get('name') or ('%s/%s (judge)' % (ref['provider'], ref['model'])))
    return ref


def _variants_block(valid, max_chars=MAX_VARIANT_CHARS):
    parts = []
    for i, a in enumerate(valid):
        ref = a['agent']
        parts.append('=== ВАРИАНТ #%d: %s (%s/%s) ===\n%s' % (
            i + 1, ref['name'], ref['provider'], ref['model'], str(a.get('content') or '')[:max_chars]))
    return '\n\n'.join(parts)


async def run_council(task, agents, judge_model=None, *, rounds=DEFAULT_ROUNDS, query_fn=None,
                      bus=None, router_lookup=None, task_kind=DEFAULT_TASK_KIND, timeout=120.0,
                      on_event=None):
    """
    Multi-agent council (R-057). -> {verdict, winner_index, winner_name, votes, provenance}.

    rounds — число раундов спора на small модели; затем голосование; затем judge (large) -> вердикт.
    """
    task = str(task or '')
    if not task.strip():
        raise ValueError('task required')
    if not callable(query_fn):
        raise ValueError('query_fn required (async callable candidate, messages, timeout -> str)')
    active = [a for a in (agents or []) if isinstance(a, dict) and a.get('enabled', True)]
    if not active:
        raise ValueError('no active agents')
    try:
        rounds = max(1, min(int(rounds), MAX_ROUNDS))
    except (TypeError, ValueError):
        rounds = DEFAULT_ROUNDS
    bus = bus if bus is not None else get_bus()
    psha = prompt_sha256(task)
    start = time.perf_counter()

    def _sse(ev):
        if on_event is not None:
            try:
                on_event(ev)
            except Exception:
                pass

    round_model = _resolve_round_model(router_lookup, task_kind, len(task) // 4)
    refs = [agent_ref(a) for a in active]
    judge_ref = _resolve_judge(judge_model)
    bus.emit('plan.created', {
        'prompt_sha256': psha, 'agents': refs, 'rounds': rounds,
        'round_model': {'provider': round_model['provider'], 'model': round_model['model']},
        'judge': judge_ref,
    })
    bus.emit('council.start', {'prompt_sha256': psha, 'agents': [r['name'] for r in refs], 'rounds': rounds})
    _sse({'type': 'status', 'content': 'Консилиум (Phase D): раунды на %s/%s, judge на %s' % (
        round_model['provider'], round_model['model'], judge_ref['model'])})

    async def ask(agent, user_content, round_no):
        ref = agent_ref(agent)
        cand = {'provider': round_model['provider'], 'model': round_model['model'], 'name': ref['name']}
        sys_msg = str(agent.get('systemPrompt') or agent.get('system_prompt') or '').strip() or DEFAULT_AGENT_SYSTEM
        messages = [{'role': 'system', 'content': sys_msg}, {'role': 'user', 'content': user_content}]
        t0 = time.perf_counter()
        try:
            text = await query_fn(cand, messages, timeout=timeout)
            return {'agent': ref, 'ok': True, 'content': str(text or ''), 'error': None,
                    'elapsed_sec': round(time.perf_counter() - t0, 2), 'round': round_no}
        except Exception as ex:
            return {'agent': ref, 'ok': False, 'content': None, 'error': str(ex),
                    'elapsed_sec': round(time.perf_counter() - t0, 2), 'round': round_no}

    rounds_info = []
    last_answers = []
    for r in range(1, rounds + 1):
        bus.emit('step.started', {'round': r, 'provider': round_model['provider'], 'model': round_model['model']})
        _sse({'type': 'round_start', 'round': r, 'provider': round_model['provider'], 'model': round_model['model']})
        if r == 1:
            user_content = task
        else:
            others = []
            for a in last_answers:
                if a.get('ok') and a.get('content') and a['agent']['name']:
                    others.append('Агент %s: %s' % (a['agent']['name'], str(a['content'])[:1500]))
            debate = '\n\n'.join(others)[:MAX_ROUND_CTX_CHARS]
            user_content = ('%s\n\n--- Ответы других агентов (раунд %d) ---\n%s\n\n'
                            'Раунд %d из %d: учти аргументы других и дай улучшенный финальный ответ.'
                            % (task, r - 1, debate, r, rounds))
        answers = await asyncio.gather(*[ask(a, user_content, r) for a in active])
        last_answers = list(answers)
        for a in last_answers:
            bus.emit('council.round', {'round': r, 'agent': a['agent']['name'], 'ok': a['ok'],
                                       'content_sha256': verdict_sha256(a.get('content') or '')})
            _sse({'type': 'agent_done', 'round': r, 'name': a['agent']['name'],
                  'provider': round_model['provider'], 'model': round_model['model'],
                  'ok': a['ok'], 'error': a['error'], 'content': a.get('content'),
                  'elapsed_sec': a['elapsed_sec']})
            if not a['ok']:
                bus.emit('error', {'round': r, 'agent': a['agent']['name'], 'error': a['error']})
        rounds_info.append({'round': r, 'provider': round_model['provider'], 'model': round_model['model'],
                            'reason': round_model['reason'],
                            'answers': [{'agent': a['agent']['name'], 'ok': a['ok'],
                                         'content_sha256': verdict_sha256(a.get('content') or '')} for a in last_answers]})
        _sse({'type': 'round', 'round': r, 'provider': round_model['provider'], 'model': round_model['model'],
              'answers': rounds_info[-1]['answers']})

    valid = [a for a in last_answers if a.get('ok') and a.get('content')]
    if not valid:
        bus.emit('error', {'prompt_sha256': psha, 'error': 'ни один агент не сформировал ответ'})
        _sse({'type': 'error', 'error': 'ни один агент не сформировал ответ'})
        prov = build_provenance(task=task, agents=[{**r, 'ok': False} for r in refs], rounds=rounds_info,
                                votes=[], judge=judge_ref, winner_index=None, verdict='')
        bus.emit('done', {'prompt_sha256': psha, 'winner_index': None})
        _sse({'type': 'meta', 'provenance': prov, 'elapsed_sec': round(time.perf_counter() - start, 2)})
        _sse({'type': 'done'})
        return {'verdict': None, 'winner_index': None, 'winner_name': None, 'votes': [],
                'provenance': prov, 'error': 'ни один агент не сформировал ответ'}

    # ---------------------------------------------------------- голосование
    variants = _variants_block(valid)
    votes = []
    for a in active:
        ref = agent_ref(a)
        vote_user = ('ЗАДАЧА ПОЛЬЗОВАТЕЛЯ:\n%s\n\nВАРИАНТЫ ОТВЕТОВ АГЕНТОВ:\n%s\n\n'
                     'Проголосуй за лучший вариант. Ответь СТРОГО в формате: Вариант #N.' % (task, variants))
        cand = {'provider': round_model['provider'], 'model': round_model['model'], 'name': ref['name']}
        try:
            raw = await query_fn(cand, [{'role': 'user', 'content': vote_user}], timeout=timeout)
            choice = _parse_choice(raw, len(valid))
        except Exception as ex:
            raw = 'error: %s' % ex
            choice = None
        rec = vote_record(ref, choice, valid[choice]['agent']['name'] if choice is not None else None, raw=raw)
        votes.append(rec)
        bus.emit('council.vote', {'voter': ref['name'], 'choice_index': rec['choice_index'],
                                  'choice_name': rec['choice_name'], 'prompt_sha256': psha})
        _sse({'type': 'vote', 'voter': ref['name'], 'choice_index': rec['choice_index'],
              'choice_name': rec['choice_name']})

    # ---------------------------------------------------------- judge (large)
    judge_ttft = None
    if len(valid) == 1:
        winner_idx = 0
        judge_used = None
        verdict_text = valid[0]['content']
    else:
        judge_used = judge_ref
        votes_block = '\n'.join('- %s -> %s' % (v['voter']['name'],
                                                 ('Вариант #%d (%s)' % (v['choice_index'] + 1, v['choice_name']))
                                                 if v['choice_index'] is not None else 'нет голоса')
                                for v in votes)
        judge_user = ('Ты — судья консилиума ИИ-агентов. ЗАДАЧА:\n%s\n\nВАРИАНТЫ ОТВЕТОВ:\n%s\n\n'
                      'ГОЛОСА АГЕНТОВ:\n%s\n\nОцени по критериям: %s. '
                      'Верни ИТОГОВЫЙ ВЕРДИКТ: сначала строка "Вариант #N" (лучший), затем краткое обоснование.'
                      % (task, variants, votes_block or '—', ', '.join(COUNCIL_CRITERIA)))
        jt0 = time.perf_counter()
        judge_raw = await query_fn({'provider': judge_ref['provider'], 'model': judge_ref['model'],
                                    'name': judge_ref['name']},
                                   [{'role': 'user', 'content': judge_user}], timeout=timeout)
        judge_ttft = round(time.perf_counter() - jt0, 2)
        winner_idx = _parse_choice(judge_raw, len(valid))
        verdict_text = str(judge_raw or '')
    verdict = valid[winner_idx]['content'] if winner_idx is not None else verdict_text
    winner_name = valid[winner_idx]['agent']['name'] if winner_idx is not None else None

    bus.emit('council.verdict', {'judge': judge_used, 'winner_index': winner_idx, 'winner_name': winner_name,
                                 'prompt_sha256': psha, 'verdict_sha256': verdict_sha256(verdict)})
    _sse({'type': 'judge_verdict', 'judge': judge_used, 'winner_index': winner_idx, 'winner_name': winner_name,
          'judge_text': verdict_text if len(valid) > 1 else None, 'criteria': list(COUNCIL_CRITERIA)})

    total_elapsed = round(max(time.perf_counter() - start, 0.001), 2)
    est_tokens = max(1, len(str(verdict_text or '')) // 4)
    tps = round(est_tokens / total_elapsed, 1)
    prov = build_provenance(
        task=task,
        agents=[{**agent_ref(a), 'ok': any(v['agent']['name'] == agent_ref(a)['name'] for v in valid)} for a in active],
        rounds=rounds_info, votes=votes, judge=judge_used, winner_index=winner_idx, verdict=verdict,
        router_decisions=[{'role': 'rounds', **round_model}, {'role': 'judge', 'provider': judge_used['provider'] if judge_used else judge_ref['provider'], 'model': judge_used['model'] if judge_used else judge_ref['model']}],
    )
    bus.emit('done', {'prompt_sha256': psha, 'winner_index': winner_idx, 'verdict_sha256': prov['verdict_sha256']})
    _sse({'type': 'meta', 'provenance': prov, 'elapsed_sec': total_elapsed,
          'ttft_sec': judge_ttft, 'tokens': est_tokens, 'tps': tps})
    _sse({'type': 'done'})
    return {'verdict': verdict, 'winner_index': winner_idx, 'winner_name': winner_name,
            'votes': votes, 'provenance': prov}


async def stream_council(task, agents, judge_model=None, **kwargs):
    """Async generator SSE-событий council: status/round_start/agent_done/round/vote/judge_verdict/meta/done/error."""
    queue = asyncio.Queue()

    async def runner():
        try:
            await run_council(task, agents, judge_model, on_event=lambda ev: queue.put_nowait(ev), **kwargs)
        except Exception as ex:
            await queue.put({'type': 'error', 'error': str(ex)})
            await queue.put({'type': 'done'})

    runner_task = asyncio.create_task(runner())
    try:
        while True:
            ev = await queue.get()
            yield ev
            if ev.get('type') == 'done':
                break
    finally:
        try:
            await runner_task
        except Exception:
            pass
