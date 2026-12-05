# -*- coding: utf-8 -*-
"""local_scan: сканер локальных моделей на диске + диагностика видимости."""
import os
import sys
from pathlib import Path

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.providers import local_scan


def _mk_ollama(home: Path):
    m = home / '.ollama' / 'models' / 'manifests' / 'library' / 'qwen2.5-coder'
    m.mkdir(parents=True)
    (m / '7b').write_text('{}')
    blobs = home / '.ollama' / 'models' / 'blobs'
    blobs.mkdir(parents=True)
    (blobs / 'sha256-aa').write_bytes(b'x' * (64 * 1024 * 1024))


def _mk_hf(home: Path):
    d = home / '.cache' / 'huggingface' / 'hub' / 'models--Qwen--Qwen2.5-Coder-7B'
    d.mkdir(parents=True)
    (d / 'config.json').write_text('{}')


def test_scan_finds_ollama_and_hf(tmp_path):
    _mk_ollama(tmp_path)
    _mk_hf(tmp_path)
    out = local_scan.scan_local_models(home=tmp_path, env={})
    kinds = {d['kind']: d for d in out['dirs']}
    assert kinds['ollama']['exists'] is True
    assert kinds['ollama']['models'] == ['library/qwen2.5-coder:7b']
    assert kinds['ollama']['size_gb'] >= 0.05
    assert kinds['huggingface']['models'] == ['Qwen/Qwen2.5-Coder-7B']
    assert out['total_models'] == 2
    assert out['total_size_gb'] > 0


def test_scan_env_override(tmp_path):
    custom = tmp_path / 'my-models'
    _mk_ollama(tmp_path)
    out = local_scan.scan_local_models(home=tmp_path / 'nohome', env={'OLLAMA_MODELS': str(custom)})
    ollama = next(d for d in out['dirs'] if d['kind'] == 'ollama')
    assert ollama['path'] == str(custom)
    assert ollama['exists'] is False  # папки нет — exists False, без ошибок
    assert out['env'].get('OLLAMA_MODELS') == str(custom)


def test_hints_when_servers_down(tmp_path):
    _mk_ollama(tmp_path)
    scan = local_scan.scan_local_models(home=tmp_path, env={})
    servers = [{'id': 'ollama', 'url': 'http://localhost:11434', 'host': '127.0.0.1', 'port': 11434, 'online': False}]
    hints = local_scan.build_hints(scan, servers)
    assert any('не отвечает' in h for h in hints)
    assert any('На диске найдено' in h for h in hints)


def test_hints_empty_when_nothing(tmp_path):
    scan = local_scan.scan_local_models(home=tmp_path, env={})
    hints = local_scan.build_hints(scan, [])
    assert any('не найдено' in h for h in hints)


def test_diagnose_shape(tmp_path):
    _mk_ollama(tmp_path)
    d = local_scan.diagnose(home=tmp_path, env={})
    assert d['success'] is True
    assert 'dirs' in d['scan'] and 'servers' in d and 'hints' in d
    assert isinstance(d['servers'], list) and all('online' in s for s in d['servers'])
