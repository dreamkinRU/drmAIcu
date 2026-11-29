# -*- coding: utf-8 -*-
"""core.voice.stt_audit — R-080 (lane16 VOICE, issue #136, §8.4): аудит выбора локального STT.

Матрица «модель → поддержка» (русский язык, размер/качество, VRAM, задержка latency/RTF),
бенчмарк tier'ов на сэмплах (WER через asr.wer + latency p50/p95 + RTF), рекомендации и дефолтный конфиг;
отчёт сохраняется в data/voice/stt_audit.json (gitignored, НЕ коммитится). Local-first: бенчмарк идёт
только через локальный ASR (local_only=True) — сэмплы не уходят в облако.
Модуль stdlib-only на import; тяжёлые зависимости — lazy; в тестах инъекция transcribe_fn/resources_fn/samples.
Метрики OBS-01: counters voice.audit.runs, gauges voice.audit.last_ms; события voice.audit; journal kind 'audit'.
"""
import time
from datetime import datetime, timezone

from core import obs as _obs
from . import asr as _asr
from . import store as _store
from .tts import percentile as _percentile

SCHEMA_VERSION = 1

# Статическая матрица по tier'ам каталога data/voice/models.json (кандидаты реестра R-072 — те же tiers).
# wer_ru_est — оценка WER на русской речи по публичным бенчмаркам Whisper (оценка, не замер на этой машине);
# фактические замеры — benchmark() → отчёт stt_audit.json.
MODEL_MATRIX = {
    'small': {
        'params_m': 244, 'disk_gb': 0.5, 'wer_ru_est': 0.18,
        'latency_class': 'fast', 'rtf_est': 0.05,
        'role': 'live/low-VRAM: eviction при VRAM >= порога, быстрый первый ответ',
    },
    'medium': {
        'params_m': 769, 'disk_gb': 1.5, 'wer_ru_est': 0.12,
        'latency_class': 'balanced', 'rtf_est': 0.15,
        'role': 'default (preferred_tier): баланс WER/latency/VRAM для русского языка',
    },
    'large': {
        'params_m': 1550, 'disk_gb': 3.1, 'wer_ru_est': 0.08,
        'latency_class': 'slow', 'rtf_est': 0.4,
        'role': 'long audio (> long_audio_sec) и hybrid retry при низкой confidence (ADR-14)',
    },
}

DEFAULT_TARGETS = {'wer_target': 0.12, 'p95_ms_target': 1500, 'report_file': 'stt_audit.json'}


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def targets(base_dir=None):
    cfg = _store.load_config(base_dir)
    audit_cfg = (cfg.get('asr') or {}).get('audit') or {}
    out = dict(DEFAULT_TARGETS)
    for k in ('wer_target', 'p95_ms_target', 'report_file'):
        if k in audit_cfg:
            out[k] = audit_cfg[k]
    return out


def report_file(base_dir=None):
    return str(targets(base_dir).get('report_file') or 'stt_audit.json')


def build_matrix(base_dir=None):
    """Матрица «модель → поддержка»: tiers каталога + статика + installed-флаги (stat файлов, без бинарников)."""
    installed = {m.get('id'): m for m in _store.installed_models(base_dir) if m.get('kind') == 'asr'}
    rows = []
    for tier in _asr.TIER_ORDER:
        info = _asr.TIERS[tier]
        stat = MODEL_MATRIX.get(tier) or {}
        inst = installed.get(tier) or {}
        rows.append({
            'tier': tier,
            'model': info['model'],
            'repo': info.get('repo', ''),
            'vram_gb': info['vram_gb'],
            'disk_gb': stat.get('disk_gb'),
            'params_m': stat.get('params_m'),
            'ru': 'full (multilingual whisper, language=ru)',
            'wer_ru_est': stat.get('wer_ru_est'),
            'latency_class': stat.get('latency_class'),
            'rtf_est': stat.get('rtf_est'),
            'role': stat.get('role', ''),
            'installed': bool(inst.get('installed')),
            'bytes': int(inst.get('bytes') or 0),
        })
    return rows


def runtime_info(base_dir=None, resources_fn=None):
    res_fn = resources_fn or (lambda: _obs.sample_resources())
    res = res_fn() or {}
    installed = [m for m in _store.installed_models(base_dir) if m.get('kind') == 'asr']
    cfg = _store.load_config(base_dir)
    return {
        'backend': _asr.backend_available(),
        'vram_usage': _asr.vram_usage(res),
        'free_vram_gb': _asr._free_vram_gb(res),
        'asr_installed': [{'id': m.get('id'), 'installed': m.get('installed'), 'bytes': m.get('bytes')} for m in installed],
        'asr_config': _store.redacted_config(cfg.get('asr') or {}),
        'cloud_asr_consent': _store.get_consent(base_dir).get('enabled', False),
        'sampled_at': _now(),
    }


def benchmark_tier(tier, samples, transcribe_fn, language='ru'):
    """Замеры одного tier'а: на каждом сэмпле — transcribe_fn(tier, audio, language) → latency ms, WER (если reference), RTF."""
    ms, wers, rtfs, errors = [], [], [], []
    ok = 0
    for s in samples:
        audio = s.get('audio') or b''
        if not audio:
            continue
        t0 = time.perf_counter()
        try:
            res = transcribe_fn(tier, audio, language) or {}
        except Exception as e:
            errors.append(str(e)[:120])
            continue
        ms.append(round((time.perf_counter() - t0) * 1000, 1))
        if res.get('success'):
            ok += 1
        ref = str(s.get('reference') or '')
        if ref:
            wers.append(round(_asr.wer(ref, res.get('text') or ''), 4))
        dur = s.get('duration_sec')
        if dur:
            rtfs.append(round((ms[-1] / 1000.0) / float(dur), 4))
    return {
        'tier': tier,
        'model': _asr.TIERS[tier]['model'],
        'samples': len(ms),
        'ok': ok,
        'ms_mean': round(sum(ms) / len(ms), 1) if ms else None,
        'ms_p50': _percentile(ms, 50),
        'ms_p95': _percentile(ms, 95),
        'wer_mean': round(sum(wers) / len(wers), 4) if wers else None,
        'rtf_mean': round(sum(rtfs) / len(rtfs), 4) if rtfs else None,
        'errors': errors[:5],
    }


def run_benchmarks(samples, tiers=None, transcribe_fn=None, language='ru'):
    """Бенчмарк по tier'ам (по умолчанию все из каталога). transcribe_fn — инъекция (в API — локальный ASR manager, local_only)."""
    fn = transcribe_fn or (lambda tier, audio, lang: _asr.get_manager().transcribe(audio, language=lang, tier=tier, local_only=True))
    tiers = [t for t in (tiers or _asr.TIER_ORDER) if t in _asr.TIERS]
    out = {}
    for tier in tiers:
        out[tier] = benchmark_tier(tier, samples, fn, language=language)
        _obs.emit('voice.audit.bench', 'stt benchmark tier', tier=tier, samples=out[tier]['samples'],
                  ms_p95=out[tier]['ms_p95'], wer_mean=out[tier]['wer_mean'])
    return {'language': language, 'tiers': out}


def recommendations(base_dir=None, resources_fn=None, benchmarks=None):
    """Рекомендации R-080: preferred tier по свободной VRAM, long-audio tier, замечания по целям WER/latency."""
    cfg = _store.load_config(base_dir)
    res_fn = resources_fn or (lambda: _obs.sample_resources())
    preferred = _asr.pick_tier(resources=res_fn(), cfg=cfg)
    tgt = targets(base_dir)
    notes = [
        'preferred_tier=%s — VRAM-aware выбор (eviction при usage >= %s → small)' % (preferred, (cfg.get('asr') or {}).get('vram_evict_threshold', 0.85)),
        'long audio (> %s с) → large-v3; низкая confidence (< %s) → hybrid retry на large (ADR-14)' % ((cfg.get('asr') or {}).get('long_audio_sec', 8), (cfg.get('asr') or {}).get('hybrid_confidence', 0.6)),
        'VRAM-бюджет: не держать ASR одновременно с vision/LLM — LRU-eviction при VRAM >= 85%% (Resource Governor, R-071)',
        'cloud ASR — только явный opt-in (R-037, consent), в микрофонном канале (R-081) запрещён (local_only)',
    ]
    if benchmarks:
        tiers = (benchmarks or {}).get('tiers') or {}
        for tier, st in tiers.items():
            wer = st.get('wer_mean')
            if wer is not None and wer > float(tgt['wer_target']):
                notes.append('ЗАМЕР: tier %s WER %.3f > цель %.2f — рассмотреть более крупную модель' % (tier, wer, float(tgt['wer_target'])))
            p95 = st.get('ms_p95')
            if p95 is not None and p95 > float(tgt['p95_ms_target']):
                notes.append('ЗАМЕР: tier %s latency p95 %.0f мс > цель %.0f мс — рассмотреть меньший tier для live' % (tier, p95, float(tgt['p95_ms_target'])))
    return {
        'preferred_tier': preferred,
        'long_audio_tier': 'large',
        'notes': notes,
    }


def run_audit(samples=None, tiers=None, transcribe_fn=None, language='ru', benchmark=False,
              base_dir=None, resources_fn=None, save=True):
    """Полный аудит R-080: матрица + runtime + (опционально) бенчмарк + рекомендации → отчёт (сохраняется в stt_audit.json)."""
    t0 = time.perf_counter()
    res_fn = resources_fn or (lambda: _obs.sample_resources())
    benchs = None
    if benchmark and samples:
        benchs = run_benchmarks(samples, tiers=tiers, transcribe_fn=transcribe_fn, language=language)
    report = {
        'schema_version': SCHEMA_VERSION,
        'generated_at': _now(),
        'language': language,
        'matrix': build_matrix(base_dir),
        'runtime': runtime_info(base_dir, res_fn),
        'benchmarks': benchs,
        'recommendations': recommendations(base_dir, res_fn, benchs),
        'targets': targets(base_dir),
    }
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    _obs.inc('voice.audit.runs', benchmark='1' if benchs else '0')
    _obs.gauge('voice.audit.last_ms', elapsed_ms)
    _obs.emit('voice.audit', 'stt audit run', benchmark=bool(benchs),
              preferred_tier=report['recommendations']['preferred_tier'], elapsed_ms=elapsed_ms)
    if save:
        _store.save_runtime_json(report_file(base_dir), report, base_dir=base_dir)
    _store.journal_append({'kind': 'audit', 'language': language, 'benchmark': bool(benchs),
                           'preferred_tier': report['recommendations']['preferred_tier'],
                           'elapsed_ms': elapsed_ms}, base_dir=base_dir)
    return report


def audit(base_dir=None, resources_fn=None):
    """Read-only аудит для GET /api/voice/audit: статик + runtime + рекомендации + benchmarks из последнего отчёта."""
    res_fn = resources_fn or (lambda: _obs.sample_resources())
    stored = load_report(base_dir) or {}
    return {
        'schema_version': SCHEMA_VERSION,
        'generated_at': _now(),
        'language': str(_store.load_config(base_dir).get('language') or 'ru'),
        'matrix': build_matrix(base_dir),
        'runtime': runtime_info(base_dir, res_fn),
        'benchmarks': stored.get('benchmarks'),
        'recommendations': recommendations(base_dir, res_fn, stored.get('benchmarks')),
        'targets': targets(base_dir),
        'last_report_at': stored.get('generated_at'),
    }


def load_report(base_dir=None):
    """Последний сохранённый отчёт data/voice/stt_audit.json (или None)."""
    data = _store.load_runtime_json(report_file(base_dir), None, base_dir=base_dir)
    return data if isinstance(data, dict) else None


def default_config_patch():
    """Дефолтный конфиг по результатам аудита R-080 (уже в store.DEFAULT_CONFIG; здесь — для docs/тестов)."""
    return {'asr': {'preferred_tier': 'medium', 'hybrid_confidence': 0.6, 'vram_evict_threshold': 0.85,
                    'audit': dict(DEFAULT_TARGETS)}}
