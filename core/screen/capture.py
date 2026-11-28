# -*- coding: utf-8 -*-
"""core.screen.capture — R-046 SCREEN-01: захват экрана в PNG (ADR-13: кэш скриншотов).

Контракт: capture(monitor: int = 0) -> {"png": bytes, "width": int, "height": int, "at": str}
(+ доп. поля monitor/backend/bytes/cache_path). monitor=0 — основной монитор.

Backend-цепочка (lazy import, пробуется по порядку): mss -> PIL.ImageGrab -> pyautogui.screenshot.
PNG кодируется stdlib-encoder'ом (zlib), поэтому модуль не тянет pillow на import.
Кэш: data/screen/shots/shot_<ts>.png с retention MAX_SHOTS (prune старых).
Нет backend'а/headless -> CaptureUnavailable (API -> 503). Метрики OBS: screen.capture.*.
В тестах — shot_factory/монки, без реального захвата экрана.
"""
import binascii
import os
import struct
import threading
import time
import zlib
from datetime import datetime, timezone

from core import obs as _obs
from . import SHOTS_DIR, journal_append

PNG_SIG = b'\x89PNG\r\n\x1a\n'

_lock = threading.RLock()


class CaptureUnavailable(RuntimeError):
    """Нет доступного backend'а захвата (headless/нет mss/pillow/pyautogui)."""


def _chunk(tag, data):
    return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', binascii.crc32(tag + data) & 0xffffffff)


def encode_png_rgb(rgb, width, height):
    """Минимальный PNG (8-bit RGB, filter 0) из сырых RGB-байт. stdlib-only."""
    if not rgb or width <= 0 or height <= 0:
        raise ValueError('empty image')
    if len(rgb) != width * height * 3:
        raise ValueError('rgb size mismatch: %d != %d' % (len(rgb), width * height * 3))
    ihdr = struct.pack('>IIBBBBB', int(width), int(height), 8, 2, 0, 0, 0)
    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]
    idat = zlib.compress(bytes(raw), 6)
    return PNG_SIG + _chunk(b'IHDR', ihdr) + _chunk(b'IDAT', idat) + _chunk(b'IEND', b'')


def bgra_to_rgb(raw):
    """BGRA (mss raw) -> RGB через slice-assign (быстро, без циклов по пикселям)."""
    out = bytearray(len(raw) // 4 * 3)
    out[0::3] = raw[2::4]
    out[1::3] = raw[1::4]
    out[2::3] = raw[0::4]
    return bytes(out)


def backends_available():
    """Lazy-probe backend'ов захвата (без самого захвата)."""
    out = {}
    try:
        import mss  # noqa: F401
        out['mss'] = True
    except Exception:
        out['mss'] = False
    try:
        from PIL import ImageGrab  # noqa: F401
        out['pillow'] = True
    except Exception:
        out['pillow'] = False
    try:
        import pyautogui  # noqa: F401
        out['pyautogui'] = True
    except Exception:
        out['pyautogui'] = False
    return out


def _grab_mss(monitor):
    import mss
    with mss.mss() as sct:
        monitors = sct.monitors
        idx = monitor + 1 if len(monitors) > 1 else 0
        if idx >= len(monitors):
            raise CaptureUnavailable('monitor %d не найден (всего %d)' % (monitor, len(monitors) - 1))
        shot = sct.grab(monitors[idx])
        return bgra_to_rgb(shot.raw), int(shot.width), int(shot.height), 'mss'


def _grab_pil(monitor):
    from PIL import ImageGrab
    img = ImageGrab.grab(all_screens=False)
    if img.mode != 'RGB':
        img = img.convert('RGB')
    return img.tobytes(), img.width, img.height, 'pillow'


def _grab_pyautogui(monitor):
    import pyautogui
    img = pyautogui.screenshot()
    if img.mode != 'RGB':
        img = img.convert('RGB')
    return img.tobytes(), img.width, img.height, 'pyautogui'


_GRABS = {'mss': _grab_mss, 'pillow': _grab_pil, 'pyautogui': _grab_pyautogui}


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def list_shots(base_dir=None):
    """Метаданные кэшированных скриншотов (новые сверху)."""
    shots_dir = base_dir or SHOTS_DIR
    if base_dir is not None:
        shots_dir = os.path.join(base_dir, 'shots')
    out = []
    try:
        names = [n for n in os.listdir(shots_dir) if n.startswith('shot_') and n.endswith('.png')]
    except OSError:
        return out
    for n in sorted(names, reverse=True):
        p = os.path.join(shots_dir, n)
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({'file': n, 'bytes': st.st_size, 'at': n[len('shot_'):-len('.png')]})
    return out


def latest_shot_path(base_dir=None):
    shots = list_shots(base_dir)
    if not shots:
        return None
    base = base_dir or SHOTS_DIR
    shots_dir = os.path.join(base, 'shots') if base_dir is not None else base
    return os.path.join(shots_dir, shots[0]['file'])


def _cache_shot(png, at, base_dir=None, max_shots=None):
    from . import MAX_SHOTS
    base = base_dir or SHOTS_DIR
    shots_dir = os.path.join(base, 'shots') if base_dir is not None else base
    max_shots = int(max_shots or MAX_SHOTS)
    with _lock:
        os.makedirs(shots_dir, exist_ok=True)
        name = 'shot_%s.png' % at.replace(':', '-').replace('.', '-')
        path = os.path.join(shots_dir, name)
        tmp = path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(png)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:
            names = sorted(n for n in os.listdir(shots_dir) if n.startswith('shot_') and n.endswith('.png'))
            for old in names[:-max_shots] if max_shots > 0 else []:
                try:
                    os.remove(os.path.join(shots_dir, old))
                except OSError:
                    pass
        except OSError:
            pass
    return os.path.relpath(path, base_dir or os.path.dirname(SHOTS_DIR))


def capture(monitor: int = 0, cache: bool = True, backend: str = None, base_dir=None, shot_factory=None):
    """R-046: захват экрана -> {"png", "width", "height", "at", ...}.

    shot_factory(monitor) -> (rgb_bytes, width, height, backend_name) — инъекция для тестов.
    """
    try:
        monitor = int(monitor or 0)
    except (TypeError, ValueError):
        monitor = 0
    t0 = time.perf_counter()
    errors = []
    order = [backend] if backend in _GRABS else list(_GRABS)
    for name in order:
        grab = shot_factory if shot_factory is not None else _GRABS[name]
        try:
            rgb, width, height, used = grab(monitor)
            if shot_factory is not None and used is None:
                used = 'fake'
            break
        except Exception as e:
            errors.append('%s: %s' % (name, str(e)[:120]))
            continue
    else:
        _obs.emit('screen.capture', 'capture unavailable', level='error', errors='; '.join(errors)[:200])
        raise CaptureUnavailable('нет backend захвата: ' + ('; '.join(errors) or 'headless'))
    png = encode_png_rgb(rgb, width, height)
    at = _ts_now()
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    cache_path = None
    if cache:
        try:
            cache_path = _cache_shot(png, at, base_dir=base_dir)
        except OSError as e:
            _obs.emit('screen.capture', 'cache write failed', level='warning', error=str(e)[:120])
    _obs.inc('screen.capture.runs', backend=used)
    _obs.gauge('screen.capture.last_ms', elapsed_ms)
    _obs.gauge('screen.capture.last_bytes', len(png))
    _obs.emit('screen.capture', 'captured %dx%d via %s' % (width, height, used),
              backend=used, monitor=monitor, width=width, height=height, bytes=len(png), elapsed_ms=elapsed_ms)
    journal_append({'kind': 'capture', 'monitor': monitor, 'backend': used,
                    'width': width, 'height': height, 'bytes': len(png),
                    'elapsed_ms': elapsed_ms, 'cached': bool(cache_path)}, base_dir=base_dir)
    return {'png': png, 'width': int(width), 'height': int(height), 'at': at,
            'monitor': monitor, 'backend': used, 'bytes': len(png), 'cache_path': cache_path}
