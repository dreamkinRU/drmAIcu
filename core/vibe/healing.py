# -*- coding: utf-8 -*-
"""core.vibe.healing — VIBE-03 (R-056): self-healing on test failure.

Auto-retry при падении self-check с другой моделью/промптом; escalation после N подряд
ПОДРЯД фейлов БЕЗ участия пользователя (сигналы: tool_call_invalid_x2, self_check_failed,
user_thumbs_down — вариант из ROADMAP §5.3). Все внешние вызовы — инъекцией (моки в тестах).
"""
import re

FAILURE_SIGNALS = ('self_check_failed', 'tool_call_invalid', 'tool_call_invalid_x2', 'user_thumbs_down')

DEFAULT_MAX_RETRIES = 3


class Healer:
    """Трекер последовательных фейлов + ротация вариантов (модель/промпт) для auto-retry."""

    def __init__(self, max_retries=DEFAULT_MAX_RETRIES, alternate_models=None):
        self.max_retries = max(1, int(max_retries))
        self.alternate_models = [dict(m) for m in (alternate_models or []) if isinstance(m, dict)]
        self.consecutive_failures = 0
        self.signals = []
        self._tool_invalid_streak = 0
        self.last_feedback = ''

    def record_failure(self, signal):
        """Фиксирует фейл, возвращает эффективный сигнал (tool_call_invalid ×2 → tool_call_invalid_x2)."""
        signal = str(signal or 'self_check_failed')
        if signal not in FAILURE_SIGNALS:
            signal = 'self_check_failed'
        if signal == 'tool_call_invalid':
            self._tool_invalid_streak += 1
            if self._tool_invalid_streak >= 2:
                signal = 'tool_call_invalid_x2'
        else:
            self._tool_invalid_streak = 0
        self.consecutive_failures += 1
        self.signals.append(signal)
        return signal

    def record_feedback(self, feedback):
        self.last_feedback = str(feedback or '')[:2000]

    def should_escalate(self):
        """Escalation после max_retries подряд фейлов — без бесконечных ретраев и без запросов к пользователю."""
        return self.consecutive_failures >= self.max_retries

    def next_variant(self, base_route, attempt):
        """Вариант для attempt (1-based): attempt 1 — базовый route, далее ротация alternate_models + feedback в prompt_suffix."""
        base = dict(base_route or {'model': None, 'provider': None, 'reason': ''})
        if attempt <= 1 or not self.alternate_models:
            model, provider = base.get('model'), base.get('provider')
        else:
            alt = self.alternate_models[(attempt - 2) % len(self.alternate_models)]
            model = alt.get('model') or base.get('model')
            provider = alt.get('provider') or base.get('provider')
        suffix = ''
        if attempt > 1 and self.last_feedback:
            suffix = ('\n\nПРЕДЫДУЩАЯ ПОПЫТКА ЗАВЕРШИЛАСЬ ОШИБКОЙ (self-healing, попытка %d): %s\n'
                      'Исправь ошибку и верни ТОЛЬКО валидный JSON-патч с operations.' % (attempt, self.last_feedback))
        return {'model': model, 'provider': provider, 'reason': base.get('reason', ''),
                'attempt': attempt, 'prompt_suffix': suffix}

    def reset(self):
        self.consecutive_failures = 0
        self.signals = []
        self._tool_invalid_streak = 0
        self.last_feedback = ''


def heal(step, base_route, healer, max_retries=None):
    """VIBE-03 auto-retry loop.

    step(variant) -> {'ok': bool, 'result': any, 'signal': str|None, 'feedback': str} — один шаг
    (генерация + preview + self-check), все внешние вызовы внутри step инъектированы.
    -> {'ok', 'result', 'attempts', 'escalated', 'signals', 'last_signal'}.
    Escalation после max_retries подряд — без участия пользователя.
    """
    healer = healer or Healer(max_retries=max_retries or DEFAULT_MAX_RETRIES)
    mr = max(1, int(max_retries or healer.max_retries))
    attempt = 0
    while attempt < mr:
        attempt += 1
        variant = healer.next_variant(base_route, attempt)
        try:
            out = step(variant) or {}
        except Exception as e:
            out = {'ok': False, 'signal': 'self_check_failed', 'feedback': 'exception: %s' % str(e)[:500]}
        if out.get('ok'):
            healer.reset()
            return {'ok': True, 'result': out.get('result'), 'attempts': attempt,
                    'escalated': False, 'signals': list(healer.signals), 'last_signal': None}
        signal = healer.record_failure(out.get('signal') or 'self_check_failed')
        healer.record_feedback(out.get('feedback') or '')
        if healer.should_escalate():
            return {'ok': False, 'result': out.get('result'), 'attempts': attempt,
                    'escalated': True, 'signals': list(healer.signals), 'last_signal': signal}
    return {'ok': False, 'result': None, 'attempts': attempt,
            'escalated': healer.should_escalate(), 'signals': list(healer.signals),
            'last_signal': healer.signals[-1] if healer.signals else None}


_JUDGE_NUM_RE = re.compile(r'#\s*(\d+)')


def parse_judge_winner(text, count):
    """Judge-выбор по '#N' (как AI-03/R-020): -> индекс 0-based или None."""
    m = _JUDGE_NUM_RE.search(str(text or ''))
    if not m:
        m = re.search(r'(?i)(?:вариант|variant|ответ|response|agent)\s*#?\s*(\d+)', str(text or ''))
    if not m:
        return None
    n = int(m.group(1))
    if 1 <= n <= max(1, int(count)):
        return n - 1
    return None


__all__ = ['Healer', 'heal', 'parse_judge_winner', 'FAILURE_SIGNALS', 'DEFAULT_MAX_RETRIES']
