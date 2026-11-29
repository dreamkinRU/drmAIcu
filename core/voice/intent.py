# -*- coding: utf-8 -*-
"""core.voice.intent — R-082 (lane24 VOICE-INTENT, §8.4, issue #154): intent-слой.

Пайплайн: вход (текст из STT или набранный) -> IntentParser.parse() -> структурированное намерение
{intent, entities, confidence, capability, params} -> IntentParser.run() -> вызов через Capability Gateway
(R-018: engine.execute_capability; WRITE/CRITICAL -> status=confirmation_required с single-use token, как R-087).

Local-first (ADR-09): парсинг — локальная модель из registry по task=chat
(`resolve_chat_model()`: core.router.matrix.lookup({'kind': 'chat', 'allow_cloud': False}) -> engine.run_task);
облако — только opt-in (allow_cloud=True). Детерминированный fast-path: явный capability ID в тексте
и keyword-rules, если LLM недоступен. Fail-closed: непонятное намерение -> intent='unknown' + clarify
(уточняющий вопрос), НИ ОДНОГО действия через Gateway.

Каждый intent — в OBS-01 (`voice.intent.*` counters/gauge + emit с correlation_id) и journal
(data/voice/journal.jsonl, kind='intent'/'intent_run', redaction SEC-02 в store).

Модуль stdlib-only на import; router/engine — lazy import внутри функций (как loop.py: нет cycle на import).
"""
import asyncio
import json
import re
import threading
import time

from core import obs as _obs
from . import store as _store

INTENT_SCHEMA_VERSION = 1

CAP_RE = re.compile(r'\b([a-z][a-z0-9_]*\.[a-z0-9_.]{2,})\b')
JSON_BLOCK_RE = re.compile(r'\{.*\}', re.DOTALL)
PATH_RE = re.compile(r'(?:[A-Za-z]:[\\/][^\s"\']+|(?:\./|/|[\w.-]+\.(?:py|md|json|ya?ml|ts|tsx|js|jsx|css|html|txt|csv|bat|ps1|sh))[\w./\\-]*)')
QUOTE_RE = re.compile(r'["«“]([^"»”]{1,200})["»”]')

UNKNOWN_INTENT = 'unknown'
EXPLICIT_INTENT = 'capability'
CHAT_INTENT = 'chat.answer'

# Белый список ключей entities -> params capability (fail-closed против injection посторонних полей в params;
# Gateway дополнительно валидирует params по schema capability).
PARAM_KEYS = frozenset({
    'path', 'rel', 'files', 'message', 'branch', 'action', 'target', 'text', 'keys',
    'x', 'y', 'query', 'limit', 'max_chars', 'staged', 'all', 'provider',
})

# Каталог намерений: intent -> capability через Gateway + ожидаемый level + keywords (детерминированный fallback).
INTENTS = {
    'git.status': {'capability': 'repos.status', 'level': 'read',
                   'keywords': ['статус', 'status', 'состояние', 'ветк', 'ветка', 'branch', 'изменени', 'грязн', 'ahead', 'behind'],
                   'desc': 'статус git-репозитория (ветка, upstream, ahead/behind, изменения)'},
    'git.log': {'capability': 'repos.log', 'level': 'read',
                'keywords': ['история', 'лог', 'log', 'коммит', 'commits', 'журнал'],
                'desc': 'история коммитов (git log)'},
    'git.diff': {'capability': 'repos.diff', 'level': 'read',
                 'keywords': ['diff', 'дифф', 'изменения', 'что изменилось', 'unstaged', 'staged'],
                 'desc': 'diff (staged/unstaged)'},
    'git.branches': {'capability': 'repos.branches', 'level': 'read',
                     'keywords': ['ветки', 'branches', 'список веток', 'все ветки'],
                     'desc': 'список веток (локальные и удаленные)'},
    'git.remote': {'capability': 'repos.remote', 'level': 'read',
                   'keywords': ['remote', 'удален', 'upstream-репозиторий', 'origin'],
                   'desc': 'remote-репозитории (URL без credentials)'},
    'git.read_file': {'capability': 'repos.read_file', 'level': 'read',
                      'keywords': ['прочитай', 'прочесть', 'read', 'содержимое файла', 'файл'],
                      'desc': 'чтение файла репозитория (защищенный allowlist)'},
    'git.sync': {'capability': 'repos.sync', 'level': 'write',
                 'keywords': ['синхронизируй', 'синхронизация', 'sync', 'запушь', 'запуш', 'обнови репозиторий'],
                 'desc': 'sync (add+commit+pull --rebase+push) — WRITE, confirm/auto по Gateway'},
    'git.commit': {'capability': 'repos.commit', 'level': 'write',
                   'keywords': ['закоммить', 'commit', 'коммит', 'зафиксируй'],
                   'desc': 'commit — WRITE, требуется подтверждение'},
    'git.push': {'capability': 'repos.push', 'level': 'write',
                 'keywords': ['запушь', 'push', 'отправь на сервер', 'опубликуй'],
                 'desc': 'push — WRITE, требуется подтверждение'},
    'git.pull': {'capability': 'repos.pull', 'level': 'write',
                 'keywords': ['pull', 'стяни', 'забери изменения', 'обновись'],
                 'desc': 'pull — WRITE, требуется подтверждение'},
    'git.fetch': {'capability': 'repos.fetch', 'level': 'write',
                  'keywords': ['fetch', 'скачай ветки'],
                  'desc': 'fetch — WRITE'},
    'git.add': {'capability': 'repos.add', 'level': 'write',
                'keywords': ['добавь в индекс', 'add', 'стейдж', 'stage'],
                'desc': 'git add — WRITE, требуется подтверждение'},
    'fs.read': {'capability': 'agent.context.read', 'level': 'read',
                'keywords': ['прочитай файл', 'открой файл', 'read file', 'покажи файл', 'что в файле'],
                'desc': 'read-only чтение файлов проекта (safe_path внутри BASE)'},
    'screen.read': {'capability': 'screen.uia.resolve', 'level': 'read',
                    'keywords': ['что на экране', 'screen', 'экран', 'посмотри на экран', 'найди на экране', 'элемент'],
                    'desc': 'поиск UI-элемента на экране (read-only resolve)'},
    'screen.action': {'capability': 'screen.uia.action', 'level': 'write',
                      'keywords': ['нажми', 'кликни', 'click', 'введи', 'type', 'hotkey', 'клавиш'],
                      'desc': 'UIA-действие (click/type/hotkeys) — WRITE, confirm через Gateway (R-087)'},
    'providers.status': {'capability': 'providers.status', 'level': 'read',
                         'keywords': ['провайдеры', 'providers', 'модели доступны', 'status провайдеров', 'ping'],
                         'desc': 'read-only ping провайдеров LLM'},
    'models.list': {'capability': 'models.list', 'level': 'read',
                    'keywords': ['какие модели', 'список моделей', 'models', 'что установлено'],
                    'desc': 'read-only список моделей локального провайдера'},
    CHAT_INTENT: {'capability': None, 'level': None,
                  'keywords': [],
                  'desc': 'свободный вопрос к ассистенту (ответ локальным LLM, без Gateway)'},
}

CLARIFY_UNKNOWN = ('Намерение не распознано — действие не выполняется. Уточните, пожалуйста: '
                   'например, «статус репозитория», «прочитай файл …», «сделай коммит», «что на экране».')
CLARIFY_NO_CAPABILITY = 'Для этого намерения нет capability через Gateway — отвечу текстом в chat.'


def resolve_chat_model(allow_cloud=False):
    """Локальная модель из registry по task=chat: router matrix lookup (ADR-09: allow_cloud=False по умолчанию,
    облако — только opt-in). -> {'provider', 'model', 'reason'} | None (matrix пустая/нет кандидата -> None, fail-closed)."""
    try:
        from core.router import matrix as _matrix
        decision = _matrix.lookup({'kind': 'chat', 'allow_cloud': bool(allow_cloud)})
        if isinstance(decision, dict) and decision.get('model') and decision.get('provider'):
            return {'provider': decision.get('provider'), 'model': decision.get('model'),
                    'reason': decision.get('reason', '')}
    except Exception:
        pass
    return None


def _default_llm(prompt):
    """engine.run_task(mode='fast'): если resolve_chat_model дал локальную модель — цель model/provider (task=chat),
    иначе fast-race по доступным кандидатам. ADR-09: allow_cloud=False -> только локальные."""
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        raise RuntimeError('engine unavailable')
    model = resolve_chat_model(allow_cloud=False)
    if model:
        return asyncio.run(engine.run_task(prompt, mode='fast', model=model['model'], provider=model['provider']))
    return asyncio.run(engine.run_task(prompt, mode='fast'))


def _default_gateway(capability_id, params, confirmation_token=None):
    from api.shared import get_engine
    engine = get_engine()
    if engine is None:
        return {'success': False, 'code': 'engine_unavailable', 'error': 'Engine not loaded'}
    return engine.execute_capability(capability_id, params=params, confirmation_token=confirmation_token)


def _default_caps():
    try:
        from api.shared import get_engine
        engine = get_engine()
        gw = getattr(engine, 'gateway', None) if engine is not None else None
        if gw is not None:
            return gw.list_capabilities()
    except Exception:
        pass
    return []


def _clamp_conf(value):
    try:
        c = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, c))


def _norm_entities(entities, max_keys=12, max_total=1500):
    """Sanitize entities из LLM: только скалары/массивы, cap по количеству ключей и длине (anti-bloat/injection)."""
    if not isinstance(entities, dict):
        return {}
    out = {}
    total = 0
    for k, v in list(entities.items())[:max_keys]:
        key = str(k)[:40]
        if not key:
            continue
        if isinstance(v, bool) or isinstance(v, (int, float)):
            out[key] = v
            total += 8
        elif isinstance(v, str):
            s = v[:300]
            out[key] = s
            total += len(s)
        elif isinstance(v, list):
            items = [str(x)[:120] for x in v[:8] if isinstance(x, (str, int, float, bool))]
            out[key] = items
            total += sum(len(x) for x in items)
        else:
            continue
        if total > max_total:
            break
    return out


def _params_from(entities):
    """params capability = entities, отфильтрованные через PARAM_KEYS (fail-closed); Gateway валидирует по schema."""
    if not isinstance(entities, dict):
        return {}
    return {k: v for k, v in entities.items() if k in PARAM_KEYS}


def _extract_json(raw):
    """Толерантный разбор JSON-ответа LLM: первый { ... } блок; None, если не JSON."""
    if not isinstance(raw, str) or '{' not in raw:
        return None
    m = JSON_BLOCK_RE.search(raw)
    candidates = []
    if m:
        candidates.append(m.group(0))
    try:
        candidates.append(raw[raw.index('{'):raw.rindex('}') + 1])
    except ValueError:
        pass
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _rules_intent(text):
    """Детерминированный keyword-fallback (когда LLM недоступен): лучший intent по числу совпадений keywords."""
    low = str(text or '').lower()
    best, best_score = None, 0
    for name, spec in INTENTS.items():
        if spec.get('capability') is None:
            continue
        score = sum(1 for kw in spec.get('keywords') or [] if kw in low)
        if score > best_score:
            best, best_score = name, score
    return best


def _rule_entities(text):
    """Эвристики entities для rules-fallback: path-like токен -> path, цитата -> message/text."""
    out = {}
    pm = PATH_RE.search(str(text or ''))
    if pm:
        out['path'] = pm.group(0)
    qm = QUOTE_RE.search(str(text or ''))
    if qm:
        out['message'] = qm.group(1)
    return out


class IntentParser:
    """R-082: parse(text) -> structured intent; run(parsed) -> Capability Gateway (WRITE -> confirmation_required)."""

    def __init__(self, llm=None, gateway=None, caps=None, base_dir=None, allow_cloud=False, max_text=2000):
        self._llm = llm or _default_llm
        self._gateway = gateway or _default_gateway
        self._caps = caps or _default_caps
        self._base_dir = base_dir
        self._allow_cloud = bool(allow_cloud)
        self._max_text = int(max_text)

    def _known_capability_ids(self):
        try:
            caps = self._caps() or []
        except Exception:
            return set()
        return {c.get('id') for c in caps if isinstance(c, dict) and c.get('id')}

    def _build_prompt(self, text):
        lines = [
            'Ты — классификатор намерений локального ассистента drmAIcu. Отвечай СТРОГО одним JSON-объектом без пояснений:',
            '{"intent": "<имя из каталога или \"unknown\">", "entities": {...}, "confidence": 0.0-1.0}',
            'Каталог намерений:',
        ]
        for name in sorted(INTENTS):
            spec = INTENTS[name]
            cap = spec.get('capability') or '(нет capability — ответ текстом)'
            lines.append('- %s -> %s: %s' % (name, cap, spec.get('desc', '')))
        lines.append('Если намерение не из каталога или неясно — intent: "unknown", без действия.')
        lines.append('Текст пользователя: %s' % json.dumps(text, ensure_ascii=False))
        return '\n'.join(lines)

    def parse(self, text, source='text', correlation_id=None):
        """текст -> {ok, intent, entities, confidence, capability, level, params, requires_confirmation, clarify, ...}.
        Fail-closed: unknown -> ok=False + clarify. Лог: OBS-01 voice.intent + journal kind='intent'."""
        t0 = time.perf_counter()
        cid = correlation_id or _obs.new_correlation_id()
        _obs.bind_correlation_id(cid)
        raw_text = str(text or '').strip()
        if not raw_text:
            return {'ok': False, 'code': 'empty_text', 'schema_version': INTENT_SCHEMA_VERSION, 'source': source,
                    'correlation_id': cid, 'intent': UNKNOWN_INTENT, 'entities': {}, 'confidence': 0.0,
                    'capability': None, 'level': None, 'params': {}, 'requires_confirmation': False,
                    'parser': 'empty', 'model': None, 'parse_ms': 0.0, 'clarify': 'Пустой ввод — нечего разбирать.'}
        text_short = raw_text[:self._max_text]
        known = self._known_capability_ids()
        model_meta = resolve_chat_model(allow_cloud=self._allow_cloud)
        llm_err = None
        parsed = None
        parser_kind = None
        m = CAP_RE.search(text_short)
        explicit_cap = m.group(1) if m and (not known or m.group(1) in known) else None
        if explicit_cap:
            parsed = {'intent': EXPLICIT_INTENT, 'entities': _rule_entities(text_short), 'confidence': 1.0}
            parser_kind = 'explicit'
        else:
            try:
                raw = self._llm(self._build_prompt(text_short))
                obj = _extract_json(raw)
                if obj is not None:
                    name = str(obj.get('intent') or '').strip().lower()
                    if name in INTENTS or name == UNKNOWN_INTENT:
                        parsed = {'intent': name, 'entities': _norm_entities(obj.get('entities')),
                                  'confidence': _clamp_conf(obj.get('confidence'))}
                        parser_kind = 'llm'
            except Exception as e:
                llm_err = str(e)[:200]
            if parsed is None:
                rule = _rules_intent(text_short)
                if rule is not None:
                    parsed = {'intent': rule, 'entities': _rule_entities(text_short), 'confidence': 0.5}
                    parser_kind = 'rules'
        if parsed is None:
            parsed = {'intent': UNKNOWN_INTENT, 'entities': {}, 'confidence': 0.0}
            parser_kind = parser_kind or 'unknown'
        intent_name = parsed['intent']
        spec = INTENTS.get(intent_name) or {}
        capability = explicit_cap or spec.get('capability')
        level = spec.get('level')
        if intent_name == EXPLICIT_INTENT:
            level = None
        entities = parsed.get('entities') or {}
        params = _params_from(entities) if capability else {}
        ok = intent_name not in (UNKNOWN_INTENT,) and (capability is not None or intent_name == CHAT_INTENT)
        requires_confirmation = bool(level in ('write', 'critical'))
        clarify = None
        if not ok:
            clarify = CLARIFY_UNKNOWN
        elif intent_name == CHAT_INTENT:
            clarify = CLARIFY_NO_CAPABILITY
        parse_ms = round((time.perf_counter() - t0) * 1000, 1)
        if ok:
            _obs.inc('voice.intent.parsed')
        else:
            _obs.inc('voice.intent.unknown')
        _obs.gauge('voice.intent.parse_ms.last', parse_ms)
        _obs.emit('voice.intent', 'intent parsed (%s)' % parser_kind, correlation_id=cid, source=str(source)[:16],
                  intent=intent_name, capability=capability, level=level, confidence=parsed['confidence'],
                  parser=parser_kind, parse_ms=parse_ms,
                  model=(model_meta or {}).get('model'), provider=(model_meta or {}).get('provider'),
                  llm_error=llm_err)
        _store.journal_append({
            'kind': 'intent', 'correlation_id': cid, 'source': str(source)[:16], 'text': text_short[:400],
            'intent': intent_name, 'capability': capability, 'level': level,
            'confidence': parsed['confidence'], 'parser': parser_kind,
            'model': (model_meta or {}).get('model'), 'provider': (model_meta or {}).get('provider'),
            'parse_ms': parse_ms,
        }, base_dir=self._base_dir)
        return {
            'ok': ok, 'schema_version': INTENT_SCHEMA_VERSION, 'source': str(source)[:16],
            'correlation_id': cid, 'text': text_short[:400], 'intent': intent_name,
            'entities': entities, 'confidence': parsed['confidence'], 'capability': capability,
            'level': level, 'params': params, 'requires_confirmation': requires_confirmation,
            'parser': parser_kind, 'model': model_meta, 'parse_ms': parse_ms, 'clarify': clarify,
        }

    def run(self, parsed, confirmation_token=None, correlation_id=None):
        """parsed intent -> Capability Gateway. WRITE/CRITICAL -> confirmation_required (confirm как R-087).
        Fail-closed: unknown intent / нет capability / capability нет в registry -> блокировка, НИ ОДНОГО вызова.
        Лог: OBS-01 voice.intent.run + journal kind='intent_run'."""
        cid = correlation_id or (parsed or {}).get('correlation_id') or _obs.new_correlation_id()
        _obs.bind_correlation_id(cid)
        parsed = parsed if isinstance(parsed, dict) else {}
        intent_name = parsed.get('intent')
        capability = parsed.get('capability')
        if not parsed.get('ok') or intent_name == UNKNOWN_INTENT or not capability:
            clarify = parsed.get('clarify') or CLARIFY_UNKNOWN
            _obs.inc('voice.intent.run_blocked')
            _obs.emit('voice.intent.run', 'intent run blocked (fail-closed)', level='warning', correlation_id=cid,
                      intent=intent_name, capability=capability, code='unknown_intent')
            return {'success': False, 'code': 'unknown_intent', 'correlation_id': cid, 'intent': intent_name,
                    'capability': capability, 'clarify': clarify, 'confirmation_required': False}
        known = self._known_capability_ids()
        if known and capability not in known:
            _obs.inc('voice.intent.run_blocked')
            _obs.emit('voice.intent.run', 'capability not in gateway registry (fail-closed)', level='warning',
                      correlation_id=cid, intent=intent_name, capability=capability, code='unknown_capability')
            return {'success': False, 'code': 'unknown_capability', 'correlation_id': cid, 'intent': intent_name,
                    'capability': capability, 'confirmation_required': False,
                    'clarify': 'Capability «%s» сейчас недоступна (нет в registry Gateway) — действие не выполняется.' % capability}
        params = parsed.get('params') if isinstance(parsed.get('params'), dict) else {}
        action = self._gateway(capability, params, confirmation_token)
        confirmation_required = isinstance(action, dict) and action.get('status') == 'confirmation_required'
        _obs.inc('voice.intent.runs')
        if confirmation_required:
            _obs.inc('voice.intent.confirmations')
        _obs.emit('voice.intent.run', 'intent -> gateway %s' % capability, correlation_id=cid, intent=intent_name,
                  capability=capability, confirmation_required=confirmation_required,
                  status=(action or {}).get('status') if isinstance(action, dict) else None,
                  ok=bool((action or {}).get('success', True)) if isinstance(action, dict) else False)
        _store.journal_append({
            'kind': 'intent_run', 'correlation_id': cid, 'intent': intent_name, 'capability': capability,
            'params': params, 'confirmation_required': confirmation_required,
            'status': (action or {}).get('status') if isinstance(action, dict) else None,
        }, base_dir=self._base_dir)
        return {
            'success': True, 'correlation_id': cid, 'intent': intent_name, 'capability': capability,
            'params': params, 'action': action, 'confirmation_required': confirmation_required,
            'requires_confirmation': bool(parsed.get('requires_confirmation')),
        }


_PARSER = None
_PARSER_LOCK = threading.Lock()


def get_parser():
    global _PARSER
    with _PARSER_LOCK:
        if _PARSER is None:
            _PARSER = IntentParser()
        return _PARSER
