# -*- coding: utf-8 -*-
"""core.router.triggers — R-053 / LLM-ROUTER-04: триггер переключения ТОЛЬКО cloud quota 429.

ADR-12, §12.1 ROADMAP_CONSOLIDATED (решение валидации 28.11.2026, вариант A):
переключение по failover-цепочке происходит ТОЛЬКО по quota 429 (rate-limit).
Никаких эвристик: timeout, 5xx, context_overflow, обрыв соединения (abort/conn)
переключение НЕ вызывают. Никакого YAML-fallback-списка (вариант B отклонён).

`classify_error()` -> 'quota_429' только если HTTP-статус ответа == 429;
во всех остальных случаях -> None (переключения нет). Сообщение об ошибке
само по себе (без статуса 429) триггером НЕ является.

R-091 (lane20 FALLBACK-CHAIN, issue #145, §8.6): цепочка local -> cloud-A -> cloud-B.
Помимо 429 (любой hop, ADR-12) для LOCAL-hop добавлены триггеры
`local_unavailable` (health: abort/connection — сервер не отвечает) и `timeout`
— см. `classify_hop_error()` и константы ниже. Для cloud-hop правило
ADR-12 §12.1 не меняется: только 429. Новые local-триггеры включаются политикой
(`local_switch_triggers` в data/router/config.json, см. core/router/failover.py);
дефолт — строгий 429-only (ADR-12 вариант A).
"""
import re

QUOTA_429 = 'quota_429'

#: Единственный триггер переключения (ADR-12 §12.1, вариант A).
SWITCH_TRIGGERS = frozenset({QUOTA_429})

#: R-091 (lane20, issue #145): триггеры LOCAL-hop — локальная недоступность (health) и таймаут.
LOCAL_UNAVAILABLE = 'local_unavailable'
HOP_TIMEOUT = 'timeout'

#: Триггеры, специфичные для tier == 'local' (включаются политикой `local_switch_triggers`).
LOCAL_SWITCH_TRIGGERS = frozenset({LOCAL_UNAVAILABLE, HOP_TIMEOUT})

#: Полный набор триггеров цепочки R-091: cloud — только 429 (ADR-12), local — плюс health/timeout.
ALL_SWITCH_TRIGGERS = SWITCH_TRIGGERS | LOCAL_SWITCH_TRIGGERS

_RATE_LIMIT_PATTERNS = (
    'rate limit', 'rate_limit', 'ratelimit', 'too many requests',
    'quota', 'quota_exceeded', 'insufficient_quota', '429',
)

_RATE_LIMIT_HEADER_KEYS = (
    'retry-after', 'x-ratelimit-remaining', 'x-ratelimit-limit',
    'x-ratelimit-reset', 'x-ratelimit-reset-seconds', 'retry-after-seconds',
)


class ProviderError(Exception):
    """Ошибка провайдера: status_code (HTTP), kind ('http'|'timeout'|'abort'|'context_overflow'|'unknown'), message, headers."""

    def __init__(self, message='', status_code=None, kind='unknown', headers=None):
        super().__init__(message)
        self.message = str(message or '')
        self.status_code = int(status_code) if isinstance(status_code, int) or (isinstance(status_code, str) and status_code.isdigit()) else None
        self.kind = str(kind or 'unknown')
        self.headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}

    def __repr__(self):
        return 'ProviderError(status=%r, kind=%r, message=%r)' % (self.status_code, self.kind, self.message[:80])


def _looks_like_rate_limit_text(text):
    t = str(text or '').lower()
    return any(p in t for p in _RATE_LIMIT_PATTERNS)


def classify_error(status_code=None, message='', headers=None, kind=None):
    """Классификация ошибки провайдера -> триггер переключения или None.

    Строго 429-only (ADR-12 §12.1): 'quota_429' возвращается ТОЛЬКО при HTTP 429.
    timeout/abort/5xx/context_overflow/любые другие статусы -> None (нет переключения).
    """
    if kind in ('timeout', 'abort', 'connection', 'context_overflow'):
        return None
    try:
        code = int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        code = None
    if code == 429:
        return QUOTA_429
    return None


def should_switch(status_code=None, message='', headers=None, kind=None):
    """True — ошибка является триггером переключения по цепочке (только quota 429)."""
    return classify_error(status_code=status_code, message=message, headers=headers, kind=kind) in SWITCH_TRIGGERS


def classify_hop_error(tier=None, status_code=None, message='', headers=None, kind=None):
    """
    R-091: классификация ошибки hop с учётом tier. 429 -> 'quota_429' для любого hop (ADR-12);
    для tier == 'local' дополнительно kind 'timeout' -> 'timeout', kind abort/connection/conn_reset
    -> 'local_unavailable' (health: сервер не отвечает). Для cloud — строго 429-only (ADR-12 §12.1).
    """
    t = classify_error(status_code=status_code, message=message, headers=headers, kind=kind)
    if t is not None:
        return t
    if str(tier or '') == 'local':
        if kind == 'timeout':
            return HOP_TIMEOUT
        if kind in ('abort', 'connection', 'conn_reset'):
            return LOCAL_UNAVAILABLE
    return None


def should_switch_hop(tier=None, status_code=None, message='', headers=None, kind=None, local_triggers=None):
    """
    R-091: решение о переключении для конкретного hop. Всегда работает 429 (ADR-12);
    local-триггеры — только если они явно включены политикой (`local_triggers`,
    по умолчанию пусто — строгий 429-only, ADR-12 §12.1 вариант A).
    """
    trigger = classify_hop_error(tier=tier, status_code=status_code, message=message, headers=headers, kind=kind)
    if trigger is None:
        return False
    if trigger in SWITCH_TRIGGERS:
        return True
    return trigger in (local_triggers or frozenset())


def parse_rate_limit_headers(headers):
    """rate-limit заголовки ответа -> {'retry_after_sec', 'remaining', 'limit', 'reset_sec'} (None, если нет)."""
    out = {'retry_after_sec': None, 'remaining': None, 'limit': None, 'reset_sec': None}
    hdrs = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    if 'retry-after' in hdrs:
        try:
            out['retry_after_sec'] = int(float(hdrs['retry-after']))
        except (TypeError, ValueError):
            out['retry_after_sec'] = None
    if 'x-ratelimit-remaining' in hdrs:
        try:
            out['remaining'] = int(float(hdrs['x-ratelimit-remaining']))
        except (TypeError, ValueError):
            out['remaining'] = None
    if 'x-ratelimit-limit' in hdrs:
        try:
            out['limit'] = int(float(hdrs['x-ratelimit-limit']))
        except (TypeError, ValueError):
            out['limit'] = None
    for key in ('x-ratelimit-reset', 'x-ratelimit-reset-seconds', 'retry-after-seconds'):
        if key in hdrs:
            try:
                out['reset_sec'] = int(float(hdrs[key]))
                break
            except (TypeError, ValueError):
                continue
    if not any(v is not None for v in out.values()) and not any(k in hdrs for k in _RATE_LIMIT_HEADER_KEYS):
        return None
    return out


def describe_trigger(trigger):
    """Человекочитаемое описание триггера для journal/explain/UI."""
    if trigger == QUOTA_429:
        return 'quota 429 (rate-limit) — единственный триггер переключения (ADR-12 §12.1)'
    if trigger == LOCAL_UNAVAILABLE:
        return 'local_unavailable (health: сервер не отвечает, abort/connection) — триггер local-hop (R-091, opt-in политикой)'
    if trigger == HOP_TIMEOUT:
        return 'timeout — триггер local-hop (R-091, opt-in политикой)'
    return ''
