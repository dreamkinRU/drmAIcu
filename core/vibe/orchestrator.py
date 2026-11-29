# -*- coding: utf-8 -*-
"""core.vibe.orchestrator — VIBE-02 (R-055): multi-model orchestration для длинных задач.

Для длинной задачи: план (декомпозиция) → для каждой подзадачи генерация несколькими
моделями (маршрутизация внутри задачи — core/router/matrix.py, lazy; fallback — engine
fallback chain) → self-check каждого кандидата → judge (R-020, parse '#N') → merge
operations победителей в один патч. Без дублирования AI-03 council. Все внешние вызовы
( llm/router/judge/self_check ) — инъекцией, в тестах моки.
"""
import asyncio
import json
import re

from .healing import parse_judge_winner

MAX_SUBTASKS = 4
MAX_MODELS = 3
MAX_RAW_EXCERPT = 4000

_GEN_PROMPT = (
    'Ты — vibe-coding агент drmAIcu (local-first). По подзадаче сгенерируй ОДИН JSON-объект патча PATCHMASTER '
    '(patch_engine.py): {"patch_id": "...", "operations": [{"target_file": "...", "type": "search_and_replace", '
    '"find": "...", "replace": "..."} или {"target_file": ..., "type": "full_replace", "full_file_content": ...} '
    'или {"target_file": ..., "type": "create", "full_file_content": ...}]}. '
    'В ответе — ТОЛЬКО JSON, без markdown-обёрток и пояснений.\n\nПодзадача: %s'
)

_JUDGE_PROMPT = (
    'Ты — judge (R-020). Дано подзадача и %d вариантов патча от разных моделей (каждый прошёл self-check или нет). '
    'Выбери ЛУЧШИЙ вариант. В ответе — ТОЛЬКО номер: #N.\n\nПодзадача: %s\n\nВарианты:\n%s'
)


def extract_patch_json(text):
    """-> dict с operations из текста LLM (raw_decode по '{'), иначе None."""
    raw = str(text or '')
    decoder = json.JSONDecoder()
    idx = 0
    best = None
    while idx < len(raw):
        brace = raw.find('{', idx)
        if brace == -1:
            break
        try:
            obj, end = decoder.raw_decode(raw, brace)
        except ValueError:
            idx = brace + 1
            continue
        if isinstance(obj, dict) and isinstance(obj.get('operations'), list):
            best = obj
        idx = end
    if best is None:
        return None
    ops = []
    for op in best['operations']:
        if isinstance(op, dict) and isinstance(op.get('target_file'), str) and op.get('target_file'):
            ops.append(op)
    if not ops:
        return None
    best['operations'] = ops
    return best


def _default_llm(prompt, model=None, provider=None):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        raise RuntimeError('engine_unavailable: AgentEngine not loaded')
    return asyncio.run(engine.run_task(prompt, mode='fast', model=model, provider=provider))


def _default_router(task):
    """lookup(task) -> {model, provider, reason}; core/router/matrix.py — параллельная lane (lazy), fallback local-first."""
    try:
        from core.router.matrix import lookup  # type: ignore
        r = lookup(task)
        if isinstance(r, dict) and (r.get('model') or r.get('provider')):
            return {'model': r.get('model'), 'provider': r.get('provider'),
                    'reason': str(r.get('reason') or 'router matrix')}
    except Exception:
        pass
    return {'model': None, 'provider': 'local', 'reason': 'default local-first (core/router/matrix.py недоступен)'}


def _default_alternates(task, base):
    """Доп. кандидаты из fallback chain engine (R-052), дедуп по model, cap MAX_MODELS."""
    out = []
    try:
        from api.shared import get_engine
        engine = get_engine()
        if engine is not None:
            for c in engine.fallback_chain() or []:
                m = {'model': c.get('model'), 'provider': c.get('provider'), 'reason': 'fallback chain'}
                if m not in out and (m.get('model') or m.get('provider')):
                    out.append(m)
    except Exception:
        pass
    seen = {(base.get('model'), base.get('provider'))}
    res = [base]
    for m in out:
        key = (m.get('model'), m.get('provider'))
        if key in seen:
            continue
        seen.add(key)
        res.append(m)
        if len(res) >= MAX_MODELS:
            break
    return res


class Orchestrator:
    """VIBE-02: план → multi-model генерация → self-check → judge → merge."""

    def __init__(self, llm=None, router=None, judge=None, self_check=None, max_models=MAX_MODELS, alternates=None):
        self._llm = llm
        self._router = router
        self._judge = judge
        self._self_check = self_check
        self._alternates = alternates or _default_alternates
        self.max_models = max(1, int(max_models))

    # ------------------------------------------------------------- defaults (lazy, инъекция в тестах)

    def _call_llm(self, prompt, model=None, provider=None):
        fn = self._llm or _default_llm
        return fn(prompt, model=model, provider=provider)

    def _call_router(self, task):
        fn = self._router or _default_router
        r = fn(task)
        return r if isinstance(r, dict) else {'model': None, 'provider': None, 'reason': str(r)}

    def _call_judge(self, prompt):
        if self._judge is not None:
            return self._judge(prompt)
        return _default_llm(prompt)

    def _call_self_check(self, patch):
        """lane36 R-111: self-check возвращает verdict dict {'success','verdict','reasons'} или bool."""
        if self._self_check is not None:
            r = self._self_check(patch)
            if isinstance(r, dict):
                return r
            return {'success': bool(r), 'verdict': 'pass' if r else 'fail', 'reasons': []}
        try:
            import patch_engine
            ok = bool(patch_engine.test_apply(patch).get('success'))
            return {'success': ok, 'verdict': 'pass' if ok else 'fail', 'reasons': [] if ok else ['test_apply failed']}
        except Exception as e:
            return {'success': False, 'verdict': 'fail', 'reasons': ['%s: %s' % (type(e).__name__, str(e)[:120])]}
    def plan(self, request):
        """Детерминированная декомпозиция длинной задачи: по предложениям/строкам, cap MAX_SUBTASKS."""
        text = str(request or '').strip()
        if not text:
            return []
        parts = [p.strip() for p in re.split(r'(?<=[.!?])\s+|\n+', text) if p.strip()]
        if len(parts) <= 1:
            return [text]
        return parts[:MAX_SUBTASKS]

    def candidates(self, task):
        base = self._call_router(task)
        try:
            alts = self._alternates(task, base)
        except Exception:
            alts = [base]
        if not isinstance(alts, list) or not alts:
            alts = [base]
        return alts[: self.max_models]

    def run(self, request, base_route=None):
        """
        -> {'success', 'patch' (merged), 'subtasks': [...], 'error'}
        Каждый subtask: кандидаты от моделей → self-check → judge → winner.
        """
        subtasks = self.plan(request)
        if not subtasks:
            return {'success': False, 'error': 'empty request', 'code': 'empty_request'}
        merged_ops = []
        report = []
        for i, st in enumerate(subtasks):
            if not base_route:
                self._call_router(st)
            cands = self.candidates(st)
            variants = []
            for c in cands:
                prompt = _GEN_PROMPT % st
                try:
                    raw = self._call_llm(prompt, model=c.get('model'), provider=c.get('provider'))
                except Exception as e:
                    variants.append({'model': c.get('model'), 'provider': c.get('provider'),
                                     'ok': False, 'error': str(e)[:300]})
                    continue
                patch = extract_patch_json(raw)
                if patch is None:
                    variants.append({'model': c.get('model'), 'provider': c.get('provider'),
                                     'ok': False, 'error': 'no valid patch JSON in response'})
                    continue
                sc = self._call_self_check(patch)  # lane36 R-111: verdict dict
                variants.append({'model': c.get('model'), 'provider': c.get('provider'),
                                 'ok': bool(sc.get('success')), 'patch': patch,
                                 'selfcheck': {'verdict': sc.get('verdict'), 'reasons': sc.get('reasons') or []},
                                 'raw_excerpt': str(raw)[:MAX_RAW_EXCERPT]})
            ok_variants = [v for v in variants if v.get('ok') and v.get('patch')]
            winner = None
            if ok_variants:
                if len(ok_variants) == 1:
                    winner = ok_variants[0]
                else:
                    listing = '\n\n'.join(
                        'Вариант #%d (%s/%s, self-check: %s):\n```json\n%s\n```' % (
                            j + 1, v.get('provider'), v.get('model'),
                            (v.get('selfcheck') or {}).get('verdict', '?'),
                            json.dumps(v['patch'], ensure_ascii=False)[:MAX_RAW_EXCERPT])
                        for j, v in enumerate(ok_variants))
                    judge_text = self._call_judge(_JUDGE_PROMPT % (len(ok_variants), st, listing))
                    idx = parse_judge_winner(judge_text, len(ok_variants))
                    winner = ok_variants[idx] if idx is not None else ok_variants[0]
            if winner is None:
                report.append({'subtask': st, 'index': i, 'ok': False,
                               'variants': [{k: v for k, v in x.items() if k not in ('patch', 'raw_excerpt')} for x in variants],
                               'error': 'no candidate passed self-check'})
                continue
            for op in winner['patch']['operations']:
                merged_ops.append(op)
            report.append({'subtask': st, 'index': i, 'ok': True,
                           'winner': {'model': winner.get('model'), 'provider': winner.get('provider')},
                           'variants': [{'model': x.get('model'), 'provider': x.get('provider'),
                                         'ok': bool(x.get('ok')), 'error': x.get('error'), 'selfcheck': x.get('selfcheck')} for x in variants]})
        if not merged_ops:
            return {'success': False, 'code': 'no_winner', 'error': 'ни один кандидат не прошёл self-check',
                    'subtasks': report}
        patch = {'patch_id': 'vibe-orch', 'description': 'VIBE-02 merged (%d subtasks)' % len(report),
                 'operations': merged_ops}
        return {'success': True, 'patch': patch, 'subtasks': report}
