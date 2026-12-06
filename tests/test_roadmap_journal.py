# -*- coding: utf-8 -*-
"""P0: core/roadmap_journal — append-only JSONL-журнал roadmap (модуль новый, runtime не читает)."""
import io
import json
import os
from pathlib import Path

import pytest

from core import roadmap_journal as rj

ROOT = Path(__file__).resolve().parent.parent


def _mk(tmp_path):
    d = tmp_path / 'data' / 'roadmap'
    d.mkdir(parents=True)
    return str(tmp_path)


def _rec(**kw):
    rec = {'type': 'lane', 'id': 'LANE-TEST-1', 'date': '06.12.2026',
           'refs': ['issue #233', 'PR #300'], 'summary': 'тест'}
    rec.update(kw)
    return rec


def test_validate_record_ok():
    assert rj.validate_record(_rec()) == []
    assert rj.validate_record(_rec(type='release', id='RELEASE-4.1.89', version='4.1.89')) == []


def test_validate_record_bad():
    assert rj.validate_record(_rec(type='bogus'))
    assert rj.validate_record(_rec(id='bad id!'))
    assert rj.validate_record(_rec(date='2026-12-06'))
    assert rj.validate_record(_rec(date='32.13.2026'))
    assert rj.validate_record(_rec(type='release', id='RELEASE-4.1.89'))  # нет version
    assert rj.validate_record(_rec(type='release', id='RELEASE-4.1.89', version='4.1'))  # не X.Y.Z
    assert rj.validate_record(_rec(type='release', id='RELEASE-9.9.9', version='4.1.89'))  # id != RELEASE-<ver>
    assert rj.validate_record('not a dict')


def test_append_read_roundtrip(tmp_path):
    root = _mk(tmp_path)
    rec, appended = rj.append_record(root, _rec())
    assert appended is True
    rec2, appended2 = rj.append_record(root, _rec(summary='дубль'))
    assert appended2 is False  # idempotent по id
    recs = rj.read_records(root)
    assert len(recs) == 1 and recs[0]['summary'] == 'тест'
    assert rj.has_record(root, 'LANE-TEST-1') is True
    assert rj.has_record(root, 'LANE-NOPE') is False


def test_append_release_helper(tmp_path):
    root = _mk(tmp_path)
    rj.append_release(root, version='4.1.89', date='06.12.2026', summary='релиз')
    recs = rj.read_records(root, rtype='release')
    assert len(recs) == 1 and recs[0]['id'] == 'RELEASE-4.1.89'


def test_append_invalid_fails_closed(tmp_path):
    root = _mk(tmp_path)
    with pytest.raises(ValueError):
        rj.append_record(root, _rec(date='bad'))
    assert rj.read_records(root) == []  # ничего не записано


def test_read_malformed_fails_closed(tmp_path):
    root = _mk(tmp_path)
    with open(rj.journal_path(root), 'w', encoding='utf-8') as f:
        f.write('{"type": "lane", "id": "LANE-OK", "date": "06.12.2026", "refs": [], "summary": "ok"}\n')
        f.write('not json\n')
    with pytest.raises(ValueError):
        rj.read_records(root)


def test_read_invalid_record_fails_closed(tmp_path):
    root = _mk(tmp_path)
    with open(rj.journal_path(root), 'w', encoding='utf-8') as f:
        f.write('{"type": "lane", "id": "LANE-BAD", "date": "2026-12-06", "refs": [], "summary": "x"}\n')
    with pytest.raises(ValueError):
        rj.read_records(root)


def test_symlink_journal_fails_closed(tmp_path):
    root = _mk(tmp_path)
    target = tmp_path / 'outside.jsonl'
    target.write_text('', encoding='utf-8')
    os.symlink(str(target), rj.journal_path(root))
    with pytest.raises(ValueError):
        rj.read_records(root)
    with pytest.raises(ValueError):
        rj.append_record(root, _rec())


def test_rotation_cap(tmp_path, monkeypatch):
    root = _mk(tmp_path)
    monkeypatch.setattr(rj, 'MAX_FILE_BYTES', 200)  # ротация по размеру, как events.py
    for i in range(8):
        rj.append_record(root, _rec(id='LANE-%d' % i, date='06.12.2026'))
    recs = rj.read_records(root)
    assert 0 < len(recs) <= rj.MAX_RECORDS
    assert recs[-1]['id'] == 'LANE-7'  # хвост сохранён


def test_config_defaults_and_source_validation(tmp_path):
    root = _mk(tmp_path)
    cfg = rj.load_config(root)
    assert cfg['journal_source'] == 'md' and cfg['shadow'] is True and cfg['schema_version'] == 1
    with open(rj.config_path(root), 'w', encoding='utf-8') as f:
        json.dump({'schema_version': 1, 'journal_source': 'jsonl', 'shadow': False}, f)
    cfg = rj.load_config(root)
    assert cfg['journal_source'] == 'jsonl' and cfg['shadow'] is False
    with open(rj.config_path(root), 'w', encoding='utf-8') as f:
        json.dump({'schema_version': 99}, f)
    with pytest.raises(ValueError):
        rj.load_config(root)
    with open(rj.config_path(root), 'w', encoding='utf-8') as f:
        json.dump({'schema_version': 1, 'journal_source': 'yaml'}, f)
    with pytest.raises(ValueError):
        rj.load_config(root)


def test_render_markdown_golden(tmp_path):
    root = _mk(tmp_path)
    rj.append_record(root, _rec())
    rj.append_release(root, version='4.1.89', date='06.12.2026', summary='релиз | v', refs=['PR #300'])
    md = rj.render_markdown(rj.read_records(root))
    lines = md.split('\n')
    assert lines[0] == '| Запись | Дата | Решение |'
    assert lines[1] == '|---|---|---|'
    assert '| LANE-TEST-1 | 06.12.2026 | тест |' in md
    assert 'релиз \\| v' in md  # pipe экранирован


def test_journal_source_default_is_md():
    """P2: dual-write включён только при shadow=true, а source по умолчанию — md (безопасный дефолт)."""
    assert rj.DEFAULT_CONFIG['journal_source'] == 'md'
    assert rj.DEFAULT_CONFIG['shadow'] is True
    text = io.open(ROOT / 'core' / 'updater' / 'versioning.py', encoding='utf-8', newline='').read()
    assert 'journal_append_release_safe' in text  # P2 wiring есть...
    assert 'if cfg.get' in text and "'shadow'" in text  # ...но gated на shadow
