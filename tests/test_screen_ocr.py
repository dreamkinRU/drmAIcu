# -*- coding: utf-8 -*-
"""Lane4 SCREEN-CAP (issue #106, R-047): юнит-тесты core/screen/ocr.py — без бинарников/моделей.

Парсинг TSV tesseract, cer(), цепочка tesseract -> paddleocr через runner/paddle_factory-инъекции,
контракт ocr() {"text","engine","boxes"}, OcrUnavailable когда все движки упали, метрики screen.ocr.*.
"""
import os
import sys

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import core.screen as _screen  # noqa: E402
from core import obs as _obs  # noqa: E402
from core.screen import capture as _cap  # noqa: E402
from core.screen import ocr as _ocr  # noqa: E402


def _png(w=4, h=2):
    return _cap.encode_png_rgb(bytes(range(w * h * 3)), w, h)


TSV = (
    'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
    '5\t1\t1\t1\t1\t1\t10\t20\t50\t12\t96.5\tПривет\n'
    '5\t1\t1\t1\t1\t2\t70\t20\t40\t12\t88.0\tмир\n'
    '5\t1\t1\t1\t2\t1\t10\t40\t60\t12\t-1.0\t\n'
    '5\t1\t1\t1\t2\t2\t10\t40\t60\t12\t91.2\tHello\n'
)


class _R:
    def __init__(self, rc, out, err=''):
        self.returncode = rc
        self.stdout = out
        self.stderr = err


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _obs.reset()
    monkeypatch.setattr(_screen, 'SCREEN_DIR', str(tmp_path))
    monkeypatch.setattr(_ocr.shutil, 'which', lambda name: '/usr/bin/tesseract' if name == 'tesseract' else None)
    yield tmp_path


def test_parse_tesseract_tsv():
    text, boxes = _ocr.parse_tesseract_tsv(TSV, min_conf=0.0)
    assert text == 'Привет мир Hello'
    assert len(boxes) == 3
    assert boxes[0] == {'text': 'Привет', 'conf': 96.5, 'left': 10, 'top': 20, 'width': 50, 'height': 12, 'line': 1}
    assert boxes[2]['line'] == 2
    text2, boxes2 = _ocr.parse_tesseract_tsv(TSV, min_conf=90.0)
    assert [b['text'] for b in boxes2] == ['Привет', 'Hello']


def test_cer():
    assert _ocr.cer('привет мир', 'привет мир') == 0.0
    assert _ocr.cer('', '') == 0.0
    assert _ocr.cer('', 'x') == 1.0
    assert 0.0 < _ocr.cer('abc', 'abd') < 1.0


def test_ocr_via_tesseract_fake_runner(tmp_path):
    runner = lambda cmd, timeout: _R(0, TSV)
    res = _ocr.ocr(_png(), runner=runner, base_dir=str(tmp_path))
    assert set(('text', 'engine', 'boxes')) <= set(res)
    assert res['engine'] == 'tesseract' and res['text'] == 'Привет мир Hello'
    assert res['words'] == 3 and res['langs'] == 'rus+eng'
    assert _obs.snapshot_metrics()['counters'].get('screen.ocr.runs:engine=tesseract') == 1
    journal = _screen.journal_read(base_dir=str(tmp_path))
    assert any(j.get('kind') == 'ocr' and j.get('engine') == 'tesseract' for j in journal)


def test_ocr_falls_back_to_paddleocr(tmp_path):
    def runner(cmd, timeout):
        return _R(1, '', err='boom')

    class _FakePaddle:
        def ocr(self, arr, cls=False):
            return [[[([0, 0], [100, 0], [100, 20], [0, 20]), ('Тест', 0.99)]]]

    res = _ocr.ocr(_png(), runner=runner, paddle_factory=lambda: _FakePaddle(), base_dir=str(tmp_path))
    assert res['engine'] == 'paddleocr' and res['text'] == 'Тест'
    assert res['boxes'][0]['conf'] == 99.0 and res['boxes'][0]['width'] == 100
    counters = _obs.snapshot_metrics()['counters']
    assert counters.get('screen.ocr.runs:engine=paddleocr') == 1


def test_ocr_unavailable_when_all_engines_fail(tmp_path):
    def runner(cmd, timeout):
        return _R(1, '', err='nope')

    def bad_factory():
        raise RuntimeError('no paddle')

    with pytest.raises(_ocr.OcrUnavailable):
        _ocr.ocr(_png(), runner=runner, paddle_factory=bad_factory, base_dir=str(tmp_path))


def test_ocr_rejects_non_png():
    with pytest.raises(_ocr.OcrUnavailable):
        _ocr.ocr(b'GIF89a')


def test_engine_available_probe(monkeypatch):
    monkeypatch.setattr(_ocr.shutil, 'which', lambda name: '/usr/bin/tesseract' if name == 'tesseract' else None)
    assert _ocr.engine_available('tesseract') is True
    assert _ocr.engine_available('paddleocr') is False
    assert _ocr.engines_available() == {'tesseract': True, 'paddleocr': False}
