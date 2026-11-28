# -*- coding: utf-8 -*-
"""core.screen.ocr — R-047 SCREEN-02: OCR экрана для «тяжёлых» UI (RU/EN), fallback-цепочка.

Контракт: ocr(image_png: bytes) -> {"text": str, "engine": str, "boxes": [...]}
(+ langs/words/elapsed_ms). boxes: {"text", "conf", "left", "top", "width", "height", "line"}.

Цепочка (конфиг ocr.engines): tesseract (CLI `tesseract <img> stdout -l rus+eng tsv`, парсинг TSV в боксы)
-> paddleocr (lazy import, .ocr() numpy-ответ в боксы). Все движки локальные; облака НЕТ.
Приёмка: точность на RU/EN текстах — метрика cer() (character error rate) для бенчмарка.
Нет ни одного движка -> OcrUnavailable (API -> 503). Метрики OBS: screen.ocr.*.
В тестах — runner/paddle_factory инъекции, без бинарников.
"""
import os
import shutil
import subprocess
import tempfile
import time

from core import obs as _obs
from . import journal_append, load_config

OCR_ENGINES = ('tesseract', 'paddleocr')

TSV_COLUMNS = ('level', 'page_num', 'block_num', 'par_num', 'line_num', 'word_num',
               'left', 'top', 'width', 'height', 'conf', 'text')


class OcrUnavailable(RuntimeError):
    """Нет ни одного доступного OCR-движка."""


def cer(reference, hypothesis):
    """Character Error Rate: Levenshtein(S+D+I)/N по символам; пустая reference -> 0.0 при пустой hypothesis, иначе 1.0."""
    ref = str(reference or '')
    hyp = str(hypothesis or '')
    if not ref:
        return 0.0 if not hyp else 1.0
    d = [[0] * (len(hyp) + 1) for _ in range(len(ref) + 1)]
    for i in range(len(ref) + 1):
        d[i][0] = i
    for j in range(len(hyp) + 1):
        d[0][j] = j
    for i in range(1, len(ref) + 1):
        for j in range(1, len(hyp) + 1):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
    return d[-1][-1] / len(ref)


def engine_available(engine):
    if engine == 'tesseract':
        return shutil.which('tesseract') is not None
    if engine == 'paddleocr':
        try:
            import paddleocr  # noqa: F401
            return True
        except Exception:
            return False
    return False


def engines_available():
    return {e: engine_available(e) for e in OCR_ENGINES}


def parse_tesseract_tsv(tsv_text, min_conf=0.0):
    """TSV-вывод tesseract -> (text, boxes). Уровень 5 = слово; conf < min_conf отбрасывается."""
    boxes = []
    lines = {}
    for ln in str(tsv_text or '').splitlines()[1:]:
        parts = ln.split('\t')
        if len(parts) < len(TSV_COLUMNS):
            continue
        row = dict(zip(TSV_COLUMNS, parts))
        try:
            if int(row['level']) != 5:
                continue
            conf = float(row['conf'])
            left, top = int(row['left']), int(row['top'])
            width, height = int(row['width']), int(row['height'])
            line_no = int(row['line_num'])
        except (TypeError, ValueError):
            continue
        word = (row['text'] or '').strip()
        if not word or conf < min_conf:
            continue
        boxes.append({'text': word, 'conf': round(conf, 1), 'left': left, 'top': top,
                      'width': width, 'height': height, 'line': line_no})
        lines.setdefault(line_no, []).append(word)
    text = ' '.join(' '.join(lines[k]) for k in sorted(lines)).strip()
    return text, boxes


def _default_runner(cmd, timeout):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def run_tesseract(image_png, langs='rus+eng', min_conf=0.0, runner=None, timeout=60):
    """Tesseract CLI: png во временный файл -> `tesseract img stdout -l <langs> tsv` -> parse_tesseract_tsv."""
    exe = shutil.which('tesseract')
    if not exe:
        raise OcrUnavailable('tesseract binary не найден в PATH')
    runner = runner or _default_runner
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tf:
        tf.write(image_png)
        tmp = tf.name
    try:
        r = runner([exe, tmp, 'stdout', '-l', str(langs or 'rus+eng'), 'tsv'], timeout=timeout)
        if getattr(r, 'returncode', 1) != 0:
            raise OcrUnavailable('tesseract rc=%s: %s' % (getattr(r, 'returncode', '?'), str(getattr(r, 'stderr', ''))[:200]))
        return parse_tesseract_tsv(getattr(r, 'stdout', ''), min_conf=min_conf)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def run_paddleocr(image_png, lang='ru', paddle_factory=None):
    """PaddleOCR (lazy): png -> np.array -> .ocr() -> (text, boxes) в том же контракте."""
    factory = paddle_factory
    if factory is None:
        from paddleocr import PaddleOCR
        factory = lambda: PaddleOCR(use_angle_cls=False, lang=lang, show_log=False)  # noqa: E731
    engine = factory()
    import io
    try:
        from PIL import Image
        import numpy as np
        arr = np.array(Image.open(io.BytesIO(image_png)).convert('RGB'))
    except Exception:
        arr = image_png
    result = engine.ocr(arr, cls=False)
    boxes = []
    words = []
    for page in result or []:
        for line in page or []:
            bbox, (word, conf) = line[0], line[1]
            xs = [p[0] for p in bbox]
            ys = [p[1] for p in bbox]
            left, top = int(min(xs)), int(min(ys))
            width, height = int(max(xs) - min(xs)), int(max(ys) - min(ys))
            text = str(word or '').strip()
            if not text:
                continue
            boxes.append({'text': text, 'conf': round(float(conf) * 100, 1) if conf is not None else -1.0,
                          'left': left, 'top': top, 'width': width, 'height': height, 'line': len(boxes)})
            words.append(text)
    return ' '.join(words).strip(), boxes


def ocr(image_png: bytes, langs: str = None, engine: str = None, base_dir=None, runner=None, paddle_factory=None):
    """R-047: OCR по цепочке движков; первый успешный результат. -> {"text", "engine", "boxes", ...}."""
    if not image_png or not image_png.startswith(b'\x89PNG'):
        raise OcrUnavailable('ожидается PNG (\\x89PNG signature)')
    cfg = load_config(base_dir).get('ocr') or {}
    langs = str(langs or cfg.get('langs') or 'rus+eng')
    min_conf = float(cfg.get('min_conf', 0.0))
    chain = [engine] if engine in OCR_ENGINES else list(cfg.get('engines') or OCR_ENGINES)
    errors = []
    for eng in chain:
        t0 = time.perf_counter()
        try:
            if eng == 'tesseract':
                text, boxes = run_tesseract(image_png, langs=langs, min_conf=min_conf, runner=runner)
            elif eng == 'paddleocr':
                text, boxes = run_paddleocr(image_png, lang=str(cfg.get('paddle_lang') or 'ru'),
                                             paddle_factory=paddle_factory)
            else:
                errors.append('%s: unknown engine' % eng)
                continue
        except Exception as e:
            errors.append('%s: %s' % (eng, str(e)[:160]))
            _obs.emit('screen.ocr', 'engine failed, fallback', level='warning', engine=eng, error=str(e)[:120])
            continue
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        _obs.inc('screen.ocr.runs', engine=eng)
        _obs.gauge('screen.ocr.last_ms', elapsed_ms)
        _obs.gauge('screen.ocr.chars.last', len(text))
        _obs.emit('screen.ocr', 'ocr via %s (%d chars, %d boxes)' % (eng, len(text), len(boxes)),
                  engine=eng, langs=langs, chars=len(text), boxes=len(boxes), elapsed_ms=elapsed_ms)
        journal_append({'kind': 'ocr', 'engine': eng, 'langs': langs, 'chars': len(text),
                        'boxes': len(boxes), 'elapsed_ms': elapsed_ms}, base_dir=base_dir)
        return {'text': text, 'engine': eng, 'boxes': boxes,
                'langs': langs, 'words': len(boxes), 'elapsed_ms': elapsed_ms}
    _obs.emit('screen.ocr', 'all engines failed', level='error', errors='; '.join(errors)[:200])
    raise OcrUnavailable('все OCR-движки недоступны: ' + ('; '.join(errors) or 'нет движков'))
