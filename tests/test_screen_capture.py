# -*- coding: utf-8 -*-
"""Lane4 SCREEN-CAP (issue #106, R-046): юнит-тесты core/screen/capture.py — без реального захвата экрана.

stdlib-PNG энкодер (roundtrip через zlib), BGRA->RGB, контракт capture() через shot_factory-инъекцию,
кэш в data/screen/shots (tmp_path) + retention, CaptureUnavailable когда нет backend'ов.
"""
import os
import struct
import sys
import zlib

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.screen as _screen  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.screen import capture as _cap  # noqa: E402


def _rgb(w, h, seed=1):
    return bytes(((x * 7 + y * 13 + seed) % 256) for y in range(h) for x in range(w) for _ in range(3))


def test_encode_png_rgb_roundtrip():
    w, h = 5, 3
    rgb = _rgb(w, h)
    png = _cap.encode_png_rgb(rgb, w, h)
    assert png.startswith(_cap.PNG_SIG)
    assert png[12:16] == b'IHDR'
    pw, ph, depth, color = struct.unpack('>IIBB', png[16:26])
    assert (pw, ph, depth, color) == (w, h, 8, 2)
    idat_len = struct.unpack('>I', png[33:37])[0]
    idat = zlib.decompress(png[41:41 + idat_len])
    stride = w * 3
    assert len(idat) == h * (1 + stride)
    for y in range(h):
        assert idat[y * (1 + stride)] == 0
        assert idat[y * (1 + stride) + 1:(y + 1) * (1 + stride)] == rgb[y * stride:(y + 1) * stride]


def test_encode_png_rgb_rejects_bad_input():
    with pytest.raises(ValueError):
        _cap.encode_png_rgb(b'', 2, 2)
    with pytest.raises(ValueError):
        _cap.encode_png_rgb(b'\x00' * 10, 2, 2)


def test_bgra_to_rgb():
    bgra = bytes([10, 20, 30, 255, 40, 50, 60, 255])
    assert _cap.bgra_to_rgb(bgra) == bytes([30, 20, 10, 60, 50, 40])


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    monkeypatch.setattr(_cap, 'SHOTS_DIR', str(tmp_path / 'shots'))
    yield tmp_path


def test_capture_contract_with_fake_factory(tmp_path):
    w, h = 8, 4
    res = _cap.capture(monitor=0, cache=True, base_dir=str(tmp_path),
                       shot_factory=lambda m: (_rgb(w, h), w, h, 'fake'))
    assert set(('png', 'width', 'height', 'at')) <= set(res)
    assert res['width'] == w and res['height'] == h
    assert res['png'].startswith(_cap.PNG_SIG)
    assert res['backend'] == 'fake' and res['monitor'] == 0 and res['bytes'] == len(res['png'])
    assert res['cache_path'] and res['cache_path'].endswith('.png')
    shot_file = os.path.join(str(tmp_path), res['cache_path'])
    assert os.path.isfile(shot_file)
    assert _cap.list_shots(base_dir=str(tmp_path)) and _cap.latest_shot_path(base_dir=str(tmp_path)) == shot_file
    journal = _screen.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'capture' and j.get('backend') == 'fake' for j in journal)
    assert _obs.snapshot_metrics()['counters'].get('screen.capture.runs:backend=fake') == 1


def test_capture_cache_retention_prunes(tmp_path, monkeypatch):
    monkeypatch.setattr(_screen, 'MAX_SHOTS', 3)
    for i in range(5):
        _cap.capture(monitor=0, cache=True, base_dir=str(tmp_path),
                     shot_factory=lambda m, i=i: (_rgb(2, 2, i), 2, 2, 'fake'))
    shots = _cap.list_shots(base_dir=str(tmp_path))
    assert len(shots) == 3


def test_capture_unavailable_without_backends(monkeypatch):
    monkeypatch.setattr(_cap, '_GRABS', {})
    with pytest.raises(_cap.CaptureUnavailable):
        _cap.capture(monitor=0, cache=False)


def test_capture_falls_through_failing_backends(monkeypatch):
    def bad(m):
        raise RuntimeError('headless')
    monkeypatch.setattr(_cap, '_GRABS', {'mss': bad})
    with pytest.raises(_cap.CaptureUnavailable) as ei:
        _cap.capture(monitor=0, cache=False)
    assert 'mss' in str(ei.value)
    monkeypatch.setattr(_cap, '_GRABS', {'mss': bad, 'pillow': lambda m: (_rgb(2, 2), 2, 2, 'pillow')})
    res = _cap.capture(monitor=0, cache=False)
    assert res['backend'] == 'pillow' and res['width'] == 2
