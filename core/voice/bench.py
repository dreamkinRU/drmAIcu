# -*- coding: utf-8 -*-
"""core.voice.bench — lane56 WAVE-9 (issue #205, ROADMAP_CONSOLIDATED §9.4 R-177 VOICE-QUALITY): RU-bench локального голоса.

- Фразы: `data/voice/bench/ru_phrases.json` (детерминированный reference, в git, ~50 RU-фраз); fallback DEFAULT_PHRASES.
- Схема: TTS (локальный piper, «камертон») синтезирует каждую фразу → audio; ASR (локальные tiers faster-whisper)
  транскрибирует audio → WER по edit-distance (`core.voice.asr.wer` поверх нормализации регистра/пунктуации) против reference.
  TTS: p50/p95 latency (ms) по всем фразам. Пороги: WER ≤ 0.06 (ASR), p95 ≤ 800 ms (TTS).
- Превышение порога → `alerts` в entry + gauges `voice.bench.asr_wer` / `voice.bench.tts_p95_ms` в OBS-01 →
  алерты R-123 в `/api/obs/alerts` (правила по этим метрикам в data/obs/alerts.json).
- История: `data/voice/bench/history.json` — envelope STORAGE_CONTRACT §8.1 (owner 'core/voice/bench', schema_version=1,
  atomic replace, fail closed на unknown schema, cap HISTORY_CAP); runtime, в .gitignore.
- Метрики OBS-01: counter `voice.bench.runs` (result=ok|fail|unavailable), `voice.bench.alerts` (kind=asr_wer|tts_p95_ms),
  gauges `voice.bench.asr_wer` / `voice.bench.tts_p95_ms`, событие `voice.bench.run`.
- Fail-closed (R-144): нет локальной модели → code `local_model_missing`, status UNAVAILABLE, bench не падает (entry ok=False);
  таймаут/ошибка TTS → fail-метрика (latency = timeout, errors++ → p95_ok=False → alert).
- Безопасность: модели только локальные (аудио не уходит в сеть); download моделей — отдельно через SSRF-gate
  (local_models). Модуль stdlib-only на import; asr_local/tts_local — lazy. В тестах — инъекция asr_fn/tts_fn
  (fake deterministic, CI проверяет только пайплайн и пороги).
"""
import json
import os
import re
import threading
import time

from guards import atomic_write_json, load_json_storage, storage_envelope, storage_write_guard
from core import obs as _obs
from . import asr as _asr
from . import store as _store
from .tts import percentile as _percentile

BENCH_SCHEMA_VERSION = 1
BENCH_OWNER = 'core/voice/bench'
HISTORY_CAP = 100
WER_TARGET = 0.06
TTS_P95_MS_TARGET = 800.0
TTS_TIMEOUT_SEC = 30.0

DEFAULT_PHRASES = [
    {'id': 'ru_001', 'text': 'Привет, как дела?'},
    {'id': 'ru_002', 'text': 'Спасибо большое за помощь.'},
    {'id': 'ru_003', 'text': 'Включи таймер на десять минут.'},
    {'id': 'ru_004', 'text': 'Какое сейчас время?'},
    {'id': 'ru_005', 'text': 'Во сколько отправляется поезд в Санкт-Петербург?'},
    {'id': 'ru_006', 'text': 'До свидания, хорошего вечера!'},
]

_PUNCT_RE = re.compile(r'[^\w\s]', re.UNICODE)
_bench_lock = threading.RLock()


def _base(base_dir=None):
    return base_dir or _store.VOICE_DIR


def _now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def bench_dir(base_dir=None):
    return os.path.join(_base(base_dir), 'bench')


def phrases_path(base_dir=None):
    return os.path.join(bench_dir(base_dir), 'ru_phrases.json')


def history_path(base_dir=None):
    return os.path.join(bench_dir(base_dir), 'history.json')


def _norm_text(s):
    """Нормализация для WER: lower + пунктуация → пробелы + схлопывание пробелов."""
    return ' '.join(_PUNCT_RE.sub(' ', str(s or '').lower()).split())


def wer(reference, hypothesis):
    """WER (edit-distance, S+D+I)/N по словам поверх нормализации; как core.voice.asr.wer."""
    return _asr.wer(_norm_text(reference), _norm_text(hypothesis))


def load_phrases(base_dir=None):
    """Reference-фразы из data/voice/bench/ru_phrases.json (read-only; fallback DEFAULT_PHRASES). -> [{'id','text'}]."""
    path = phrases_path(base_dir)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        items = raw.get('phrases') if isinstance(raw, dict) else None
        if isinstance(items, list) and items:
            out = []
            seen = set()
            for it in items:
                if not isinstance(it, dict):
                    continue
                pid = str(it.get('id') or '').strip()
                text = str(it.get('text') or '').strip()
                if pid and text and pid not in seen:
                    seen.add(pid)
                    out.append({'id': pid, 'text': text})
            if out:
                return out
    except (OSError, ValueError):
        pass
    return [dict(p) for p in DEFAULT_PHRASES]


def status(base_dir=None):
    """Read-only статус моделей bench: ok | unavailable (fail-closed, code local_model_missing)."""
    from . import asr_local as _asr_local
    from . import tts_local as _tts_local
    base = _base(base_dir)
    tiers = _asr_local.installed_tiers(base)
    voices = _tts_local.installed_voices(base)
    ok = bool(tiers) and bool(voices)
    return {'status': 'ok' if ok else 'unavailable',
            'code': None if ok else 'local_model_missing',
            'asr_tiers': tiers, 'tts_voices': voices,
            'phrases_count': len(load_phrases(base)),
            'detail': '' if ok else 'нет установленных локальных моделей (asr tiers: %s, tts voices: %s); '
                                    'скачать: POST /api/voice/local/download' % (tiers or 'нет', voices or 'нет')}


def _default_tts_fn(text, voice=None, base_dir=None):
    """Локальный TTS (piper): text → (audio_bytes, elapsed_ms). Исключение → fail-метрика в bench."""
    import base64
    from . import tts_local as _tts_local
    res = _tts_local.get_manager(base_dir=base_dir).synthesize(text, voice=voice)
    if not res.get('success'):
        raise RuntimeError(str(res.get('code') or 'tts_failed'))
    return base64.b64decode(res.get('audio_b64') or ''), res.get('elapsed_ms')


def _default_asr_fn(audio_bytes, tier, base_dir=None):
    """Локальный ASR (faster-whisper tier): audio → (text, elapsed_ms). Исключение → ошибка фразы в bench."""
    from . import asr_local as _asr_local
    res = _asr_local.get_manager(base_dir=base_dir).transcribe(audio_bytes, language=_store.VOICE_LANGUAGE, tier=tier)
    if not res.get('success'):
        raise RuntimeError(str(res.get('code') or 'asr_failed'))
    return str(res.get('text') or ''), res.get('elapsed_ms')


def run_bench(tier=None, voice=None, limit=None, asr_fn=None, tts_fn=None,
              wer_target=WER_TARGET, tts_p95_ms_target=TTS_P95_MS_TARGET,
              tts_timeout_sec=TTS_TIMEOUT_SEC, base_dir=None):
    """R-177: прогон RU-bench. Возвращает entry (и пишет историю + OBS-01); не бросает исключений наружу.

    tier — один ASR-tier (иначе все installed); voice — id голоса TTS (иначе первый installed);
    limit — обрезать число фраз; asr_fn(audio, tier) → (text, ms), tts_fn(text, voice) → (audio, ms) — инъекция для тестов/CI.
    Нет моделей → {'ok': False, 'code': 'local_model_missing', 'status': 'unavailable', ...} (fail-closed)."""
    base = _base(base_dir)
    phrases = load_phrases(base)
    try:
        if limit is not None:
            phrases = phrases[:max(1, int(limit))]
    except (TypeError, ValueError):
        pass
    from . import asr_local as _asr_local
    from . import tts_local as _tts_local
    if tier is not None and tier not in _asr.TIERS:
        return {'ts': _now_iso(), 'ok': False, 'status': 'error', 'code': 'unknown_tier', 'tier': str(tier),
                'known_tiers': list(_asr.TIERS), 'error': 'неизвестный tier %r (есть: %s)' % (tier, list(_asr.TIERS))}
    tiers = [tier] if tier else _asr_local.installed_tiers(base)
    voices = _tts_local.installed_voices(base)
    voice = voice or (voices[0] if voices else None)
    try:
        wer_target = float(wer_target)
        tts_p95_ms_target = float(tts_p95_ms_target)
        tts_timeout_sec = max(0.001, float(tts_timeout_sec))
    except (TypeError, ValueError):
        wer_target, tts_p95_ms_target, tts_timeout_sec = WER_TARGET, TTS_P95_MS_TARGET, TTS_TIMEOUT_SEC
    t0 = time.perf_counter()
    if not tiers or not voices or voice is None:
        entry = {'ts': _now_iso(), 'ok': False, 'status': 'unavailable', 'code': 'local_model_missing',
                 'phrases': len(phrases), 'asr_tiers': tiers, 'tts_voices': voices,
                 'alerts': [], 'error': 'нет установленных локальных моделей (скачать: POST /api/voice/local/download)'}
        _record(entry, base, result='unavailable')
        return entry
    if asr_fn is None:
        asr_fn = lambda audio, t: _default_asr_fn(audio, t, base_dir=base)  # noqa: E731
    if tts_fn is None:
        tts_fn = lambda text, v=None: _default_tts_fn(text, voice=v or voice, base_dir=base)  # noqa: E731
    timeout_ms = tts_timeout_sec * 1000.0
    # TTS-проход (камертон): каждая фраза → audio один раз (общее для всех tiers)
    tts_ms, tts_errors, audio_by_id = [], 0, {}
    for p in phrases:
        try:
            t = time.perf_counter()
            wav, ms = tts_fn(p['text'], voice)
            ms = float(ms) if ms is not None else (time.perf_counter() - t) * 1000.0
            if ms > timeout_ms:
                raise TimeoutError('tts timeout %.1f ms > %.1f ms' % (ms, timeout_ms))
            tts_ms.append(round(ms, 1))
            audio_by_id[p['id']] = wav
        except Exception:
            tts_errors += 1
            tts_ms.append(round(timeout_ms, 1))  # fail-метрика: таймаут/ошибка считаются как timeout
    tts_p50 = _percentile(tts_ms, 50)
    tts_p95 = _percentile(tts_ms, 95)
    tts_p95_ok = tts_p95 is not None and tts_p95 <= tts_p95_ms_target and tts_errors == 0
    # ASR-проход по каждому tier
    asr_results = {}
    for t in tiers:
        wers, latencies, errors = [], [], 0
        for p in phrases:
            wav = audio_by_id.get(p['id'])
            if wav is None:
                errors += 1
                continue
            try:
                text, ms = asr_fn(wav, t)
                wers.append(wer(p['text'], text))
                if ms is not None:
                    latencies.append(float(ms))
            except Exception:
                errors += 1
        wer_mean = round(sum(wers) / len(wers), 4) if wers else None
        asr_results[t] = {'tier': t, 'n': len(wers), 'errors': errors, 'wer': wer_mean,
                          'wer_max': round(max(wers), 4) if wers else None,
                          'ms_p50': _percentile(latencies, 50), 'ms_p95': _percentile(latencies, 95),
                          'wer_ok': errors == 0 and wer_mean is not None and wer_mean <= wer_target}
    alerts = []
    for t in tiers:
        r = asr_results[t]
        if not r['wer_ok']:
            alerts.append('asr_wer: tier=%s wer=%s > %.2f (errors=%d)' % (t, r['wer'], wer_target, r['errors']))
    if not tts_p95_ok:
        alerts.append('tts_p95_ms: voice=%s p95=%s > %.0f (errors=%d)' % (voice, tts_p95, tts_p95_ms_target, tts_errors))
    entry = {'ts': _now_iso(), 'ok': not alerts, 'status': 'ok', 'code': '',
             'phrases': len(phrases), 'voice': voice,
             'wer_target': wer_target, 'tts_p95_ms_target': tts_p95_ms_target,
             'tts': {'voice': voice, 'n': len(tts_ms), 'errors': tts_errors,
                     'p50_ms': tts_p50, 'p95_ms': tts_p95, 'p95_ok': tts_p95_ok},
             'asr': asr_results, 'alerts': alerts,
             'elapsed_ms': round((time.perf_counter() - t0) * 1000, 1)}
    _record(entry, base, result='ok' if entry['ok'] else 'fail', alerts=alerts)
    return entry


def _record(entry, base, result, alerts=()):
    """История (envelope) + OBS-01 метрики; никогда не бросает."""
    record_history(entry, base_dir=base)
    try:
        _obs.inc('voice.bench.runs', result=result)
        worst_wer = None
        for r in (entry.get('asr') or {}).values():
            w = r.get('wer')
            if isinstance(w, (int, float)) and (worst_wer is None or w > worst_wer):
                worst_wer = w
        tts_p95 = (entry.get('tts') or {}).get('p95_ms')
        if worst_wer is not None:
            _obs.gauge('voice.bench.asr_wer', worst_wer)
        if isinstance(tts_p95, (int, float)):
            _obs.gauge('voice.bench.tts_p95_ms', tts_p95)
        for a in alerts or []:
            _obs.inc('voice.bench.alerts', kind='asr_wer' if str(a).startswith('asr_wer') else 'tts_p95_ms')
        _obs.emit('voice.bench.run', 'voice bench result=%s alerts=%d' % (result, len(alerts or [])),
                  level='info' if result == 'ok' else 'warning',
                  result=result, phrases=entry.get('phrases'), asr_wer=worst_wer, tts_p95_ms=tts_p95,
                  alerts=list(alerts or []), code=entry.get('code') or '')
    except Exception:
        pass


def _load_history(base_dir=None):
    res = load_json_storage(history_path(base_dir), BENCH_SCHEMA_VERSION)
    if res['state'] == 'OK' and isinstance(res['data'], dict):
        items = res['data'].get('history')
        if isinstance(items, list):
            return [e for e in items if isinstance(e, dict)], ''
        return [], ''
    if res['state'] == 'MISSING':
        return [], ''
    return [], '%s: %s' % (res['state'], res.get('error', ''))


def record_history(entry, base_dir=None):
    """Append в data/voice/bench/history.json (envelope, cap HISTORY_CAP, fail closed — не затирает unknown schema)."""
    path = history_path(base_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _bench_lock:
        items, load_err = _load_history(base_dir)
        if load_err:
            return False
        rec = dict(entry)
        rec['seq'] = max([e.get('seq') or 0 for e in items] + [0]) + 1
        items.append(rec)
        items = items[-HISTORY_CAP:]
        guard_err = storage_write_guard(path, BENCH_SCHEMA_VERSION)
        if guard_err:
            return False
        atomic_write_json(path, storage_envelope(BENCH_OWNER, {'history': items}, BENCH_SCHEMA_VERSION))
        return True


def list_history(limit=100, base_dir=None):
    items, load_err = _load_history(base_dir)
    items.sort(key=lambda e: (e.get('ts') or '', e.get('seq') or 0), reverse=True)
    return items[:max(1, int(limit))], load_err


def bench_view(base_dir=None):
    """Read-only view для GET /api/voice/bench."""
    base = _base(base_dir)
    st = status(base)
    phrases = load_phrases(base)
    items, load_err = list_history(limit=100, base_dir=base)
    return {'status': st['status'], 'code': st.get('code'), 'detail': st.get('detail', ''),
            'asr_tiers': st['asr_tiers'], 'tts_voices': st['tts_voices'],
            'thresholds': {'asr_wer': WER_TARGET, 'tts_p95_ms': TTS_P95_MS_TARGET},
            'phrases': phrases, 'phrases_count': len(phrases),
            'history': items, 'latest': items[0] if items else None,
            'load_error': load_err, 'path': history_path(base)}
