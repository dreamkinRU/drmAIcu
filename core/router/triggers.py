# -*- coding: utf-8 -*-
"""core.router.triggers — R-053 / LLM-ROUTER-04: триггер переключения ТОЛЬКО cloud quota 429.

ADR-12, §12.1 ROADMAP_CONSOLIDATED (решение валидации 28.11.2026, вариант A):
переключение по failover-цепочке происходит ТОЛЬКО по quota 429 (rate-limit).
Никаких эвристик: timeout, 5xx, context_overflow, обрыв соединения (abort/conn)
переключение НЕ вызывают. Никакого YAML-fallback-списка (вариант B отклонён).

`classify_error()` -> 'quota_429' только если HTTP-статус ответа == 429;
во всех остальных случаях -> None (переключения нет). Сообщение об ошибке
само по себе (без статуса 429) триггером НЕ является.
"""
import re

QUOTA_429 = 'quota_429'

#: Единственный триггер переключения (ADR-12 §12.1, вариант A).
SWITCH_TRIGGERS = frozenset({QUOTA_429})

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
    return ''
