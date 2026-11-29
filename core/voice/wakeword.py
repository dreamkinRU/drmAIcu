# -*- coding: utf-8 -*-
"""core.voice.wakeword — R-084 (lane25 VOICE-DIALOG, issue #155, §8.4): wake word engine поверх R-034 (vad.py).

openWakeWord (primary) или аналог — локально, маленькая ONNX-модель (единицы МБ; VRAM-claim учитывается в
dialog-сессии channel.py: consumer 'voice' через providers_profile.admit_local_model, R-071). Строго opt-in:
по умолчанию ВЫКЛ (vad.wake_word.enabled=false) — иначе локальные срабатывания. При отсутствии пакета
openwakeword или файла модели — available=false с причиной (ничего не скачиваем автоматически). Порог
threshold + refractory_ms (анти-дребезг). Метрики OBS-01: counter voice.wakeword.hits, gauge
voice.wakeword.score.last. stdlib-only на import; openwakeword/numpy — lazy import внутри detect.
"""
import threading
import time

from core import obs as _obs
from . import store as _store
from . import vad as _vad

DEFAULT_MODEL = 'hey_jarvis'
DEFAULT_THRESHOLD = 0.5
DEFAULT_REFRACTORY_MS = 2000
DEFAULT_VRAM_GB = 0.05


def _ww_cfg(cfg):
    return ((cfg or {}).get('vad') or {}).get('wake_word') or {}


def model_installed(model_name, base_dir=None):
    """Файл модели wake word лежит в data/voice/models/wakeword/ (stat, бинарник не читаем)."""
    for m in _store.installed_models(base_dir):
        if m.get('kind') == 'wakeword' and m.get('id') == model_name:
            return bool(m.get('installed'))
    return False


class WakeWordEngine:
    """
    Wake word поверх vad.WakeWord (openWakeWord, lazy): feed(chunk, enabled=None) -> [{'type': 'wake_word', ...}]
    при score >= threshold и прошествии refractory_ms с последнего срабатывания. enabled=None — из конфига
    (vad.wake_word.enabled, по умолчанию ВЫКЛ); сессия может передать enabled=True явно.
    """

    def __init__(self, detector=None, base_dir=None, model_name=None, threshold=None, refractory_ms=None, now_fn=None):
        self._base_dir = base_dir
        self._detector = detector
        self._model_name = model_name
        self._threshold = threshold
        self._refractory_ms = refractory_ms
        self._now = now_fn or time.time
        self._lock = threading.RLock()
        self._last_trigger = None

    def _cfg(self):
        return _store.load_config(self._base_dir)

    @property
    def model_name(self):
        return str(self._model_name or _ww_cfg(self._cfg()).get('model') or DEFAULT_MODEL)

    @property
    def threshold(self):
        if self._threshold is not None:
            return float(self._threshold)
        return float(_ww_cfg(self._cfg()).get('threshold', DEFAULT_THRESHOLD))

    @property
    def refractory_ms(self):
        if self._refractory_ms is not None:
            return int(self._refractory_ms)
        return int(_ww_cfg(self._cfg()).get('refractory_ms', DEFAULT_REFRACTORY_MS))

    @property
    def enabled(self):
        return bool(_ww_cfg(self._cfg()).get('enabled', False))

    @property
    def vram_gb(self):
        catalog = _store.load_catalog(self._base_dir)
        info = ((catalog.get('wakeword') or {}).get('models') or {}).get(self.model_name) or {}
        try:
            return float(info.get('vram_gb', DEFAULT_VRAM_GB))
        except (TypeError, ValueError):
            return DEFAULT_VRAM_GB

    def _detect(self, chunk):
        if self._detector is not None:
            return float(self._detector(chunk) or 0.0)
        ww = _vad.WakeWord(enabled=True, base_dir=self._base_dir, model_name=self.model_name)
        return ww.detect(chunk)

    def feed(self, chunk, enabled=None):
        """PCM16 chunk -> список событий; wake_word при срабатывании (с учётом refractory)."""
        chunk = bytes(chunk or b'')
        on = self.enabled if enabled is None else bool(enabled)
        if not chunk or not on:
            return []
        try:
            score = self._detect(chunk)
        except Exception as e:
            return [{'type': 'wakeword_error', 'ts': self._now(), 'error': str(e)[:120]}]
        _obs.gauge('voice.wakeword.score.last', round(score, 4))
        with self._lock:
            last = self._last_trigger
            if score >= self.threshold and (last is None or (self._now() - last) * 1000.0 >= self.refractory_ms):
                self._last_trigger = self._now()
                _obs.inc('voice.wakeword.hits', model=self.model_name)
                _obs.emit('voice.wakeword', 'wake word detected', model=self.model_name, score=round(score, 4))
                return [{'type': 'wake_word', 'ts': self._last_trigger, 'score': round(score, 4), 'model': self.model_name}]
        return []

    def reset(self):
        with self._lock:
            self._last_trigger = None

    def status(self):
        """enabled/model/backend/threshold/installed/available/reason — при отсутствии пакета/модели available=false."""
        cfg_ww = _ww_cfg(self._cfg())
        info = _vad.wakeword_available()
        model = self.model_name
        installed = model_installed(model, base_dir=self._base_dir)
        available = bool(info.get('available')) and installed
        if not info.get('available'):
            reason = str(info.get('detail') or 'openwakeword недоступен')
        elif not installed:
            reason = 'модель wake word не скачана: %s (data/voice/models/wakeword/, см. data/voice/README.md)' % model
        else:
            reason = 'ok'
        catalog = _store.load_catalog(self._base_dir)
        return {
            'enabled': bool(cfg_ww.get('enabled', False)),
            'model': model,
            'backend': (catalog.get('wakeword') or {}).get('backend', 'openwakeword'),
            'threshold': self.threshold,
            'refractory_ms': self.refractory_ms,
            'vram_gb': self.vram_gb,
            'installed': installed,
            'available': available,
            'reason': reason,
        }

    def set_enabled(self, enabled, extra=None):
        """Персист vad.wake_word.enabled (+ опционально threshold/model/refractory_ms) в config.json."""
        ww = {'enabled': bool(enabled)}
        if isinstance(extra, dict):
            ww.update(extra)
        merged = _store.save_config({'vad': {'wake_word': ww}}, base_dir=self._base_dir)
        return _ww_cfg(merged)


_WW = None
_WW_LOCK = threading.Lock()


def get_wakeword():
    global _WW
    with _WW_LOCK:
        if _WW is None:
            _WW = WakeWordEngine()
        return _WW


def make_wakeword(cfg=None, base_dir=None, detector=None):
    cfg = cfg or _store.load_config(base_dir)
    ww_cfg = _ww_cfg(cfg)
    return WakeWordEngine(
        detector=detector,
        base_dir=base_dir,
        model_name=ww_cfg.get('model'),
        threshold=ww_cfg.get('threshold'),
        refractory_ms=ww_cfg.get('refractory_ms'),
    )
