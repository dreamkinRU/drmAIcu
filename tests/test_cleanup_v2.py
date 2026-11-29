# -*- coding: utf-8 -*-
"""R-165 cleanup v2: классификация мусора и apply в project_archive (восстановимо)."""
import json
import os

import patch_engine
import api.routes_project as rp


def test_classify_cache_and_tmp_are_safe_delete():
    c = rp._cleanup_v2_classify('x.pyc', 'core/__pycache__/x.pyc', 10, False)
    assert c['action'] == 'delete' and c['safe'] and c['category'] == 'cache'
    c = rp._cleanup_v2_classify('journal.json.tmp', 'data/updater/journal.json.tmp', 100, False)
    assert c['action'] == 'delete' and c['safe'] and c['category'] == 'tmp'


def test_classify_parked_and_backups_are_review_not_auto_delete():
    c = rp._cleanup_v2_classify('big.bin', 'data/updater/parked/abc/big.bin', 10**9, False)
    assert c['action'] == 'review' and c['safe'] is False
    c = rp._cleanup_v2_classify('skill.md.bak', 'data/skills/.backups/x/skill.md.bak', 10, False)
    assert c['action'] == 'review' and c['safe'] is False


def test_classify_critical_and_link_are_keep():
    c = rp._cleanup_v2_classify('main.py', 'main.py', 10, False)
    assert c['action'] == 'keep'
    c = rp._cleanup_v2_classify('link.py', 'link.py', 0, True)
    assert c['action'] == 'keep' and c['safe'] is False


def _setup_tmp_project(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, 'BASE', str(tmp_path))
    monkeypatch.setattr(patch_engine, 'BASE', str(tmp_path))
    archive = tmp_path / 'project_archive'
    archive.mkdir()
    monkeypatch.setattr(rp, 'PROJ_ARCHIVE', str(archive))
    monkeypatch.setattr(rp, 'PROJECT_HISTORY_FILE', str(tmp_path / '.project-history.json'))
    monkeypatch.setattr(rp, 'important_set', lambda: set())
    monkeypatch.setattr(rp, 'check_local_browser_request', lambda *a, **k: None)
    (tmp_path / 'core/__pycache__').mkdir(parents=True)
    (tmp_path / 'core/__pycache__/x.pyc').write_bytes(b'\x00' * 10)
    (tmp_path / 'data/updater').mkdir(parents=True)
    (tmp_path / 'data/updater/journal.json.tmp').write_text('{}')
    (tmp_path / 'data/updater/parked').mkdir()
    (tmp_path / 'data/updater/parked/big.bin').write_bytes(b'\x00' * 100)
    (tmp_path / 'main.py').write_text('print(1)')
    (tmp_path / 'README.md').write_text('# hi')


def test_scan_groups_and_summary(tmp_path, monkeypatch):
    _setup_tmp_project(tmp_path, monkeypatch)
    files, summary = rp.cleanup_v2_scan()
    by_path = {f['path']: f for f in files}
    assert by_path['core/__pycache__/x.pyc']['action'] == 'delete'
    assert by_path['data/updater/journal.json.tmp']['action'] == 'delete'
    assert by_path['data/updater/parked/big.bin']['action'] == 'review'
    assert by_path['main.py']['action'] == 'keep'
    assert by_path['README.md']['action'] == 'keep'
    assert summary['delete_safe_count'] == 2
    assert summary['review_count'] == 1


def test_apply_moves_only_safe_delete_into_archive(tmp_path, monkeypatch):
    _setup_tmp_project(tmp_path, monkeypatch)
    files, _ = rp.cleanup_v2_scan()
    safe = [f['path'] for f in files if f['action'] == 'delete' and f['safe']]
    assert set(safe) == {'core/__pycache__/x.pyc', 'data/updater/journal.json.tmp'}
    # попытка подсунуть небезопасный путь — должен быть skipped
    r = rp.s_cleanup_v2_apply({'paths': safe + ['data/updater/parked/big.bin', 'main.py']}, None)
    data = json.loads(r.body)
    assert data['success'] is True
    assert data['processed'] == len(safe)
    assert 'data/updater/parked/big.bin' in data['skipped'] and 'main.py' in data['skipped']
    # файлы перемещены в архив, восстановимы
    stamp_dir = os.path.join(str(tmp_path), 'project_archive')
    moved = []
    for root, _, names in os.walk(stamp_dir):
        moved += [os.path.relpath(os.path.join(root, n), stamp_dir) for n in names]
    assert any(p.endswith('x.pyc') for p in moved)
    assert any(p.endswith('journal.json.tmp') for p in moved)
    # оригиналы удалены из рабочей зоны
    assert not os.path.exists(tmp_path / 'core/__pycache__/x.pyc')
    # parked и main.py на месте
    assert os.path.exists(tmp_path / 'data/updater/parked/big.bin')
    assert os.path.exists(tmp_path / 'main.py')


def test_apply_rejects_empty(monkeypatch, tmp_path):
    _setup_tmp_project(tmp_path, monkeypatch)
    r = rp.s_cleanup_v2_apply({'paths': []}, None)
    data = json.loads(r.body)
    assert data['success'] is False
