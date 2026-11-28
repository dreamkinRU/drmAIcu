# -*- coding: utf-8 -*-
"""Lane4 VIBE (issue #110): core/vibe/__init__.py — state envelope (STORAGE_CONTRACT §8.1), journal, confirmations.

Fail closed на unknown schema_version (no downgrade), redaction в journal, single-use tokens.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import vibe as _vibe  # noqa: E402


@pytest.fixture(autouse=True)
def _clean(tmp_path):
    _vibe.reset_cache()
    yield tmp_path
    _vibe.reset_cache()


def test_state_envelope_roundtrip(tmp_path):
    s = _vibe.empty_state()
    s['runs']['r1'] = {'run_id': 'r1', 'status': 'preview_ready'}
    assert _vibe.save_state(s, base_dir=str(tmp_path)) is None
    raw = json.loads(open(_vibe._paths(str(tmp_path))['state'], encoding='utf-8').read())
    assert raw['owner'] == 'core/vibe'
    assert raw['schema_version'] == 1
    assert raw['data']['runs']['r1']['status'] == 'preview_ready'
    data, err = _vibe.load_state(base_dir=str(tmp_path))
    assert err is None
    assert data['runs']['r1']['run_id'] == 'r1'
    assert 'counters' in data


def test_state_missing_is_none_no_error(tmp_path):
    data, err = _vibe.load_state(base_dir=str(tmp_path))
    assert data is None and err is None


def test_state_unknown_schema_fail_closed_and_no_downgrade(tmp_path):
    p = _vibe._paths(str(tmp_path))['state']
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        json.dump({'owner': 'core/vibe', 'schema_version': 99, 'data': {'runs': {}}}, f)
    data, err = _vibe.load_state(base_dir=str(tmp_path))
    assert data is None
    assert 'UNKNOWN_SCHEMA' in err
    # write guard: перезапись поверх unknown schema запрещена
    assert _vibe.save_state(_vibe.empty_state(), base_dir=str(tmp_path)) is not None
    with open(p, encoding='utf-8') as f:
        assert json.load(f)['schema_version'] == 99


def test_state_corrupt_fail_closed(tmp_path):
    p = _vibe._paths(str(tmp_path))['state']
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write('{not json')
    data, err = _vibe.load_state(base_dir=str(tmp_path))
    assert data is None and 'CORRUPT' in err


def test_journal_redaction_and_filters(tmp_path):
    e1 = _vibe.journal_append({'kind': 'vibe.run', 'run_id': 'r1', 'request': 'token=abc123 password: hunter2'}, base_dir=str(tmp_path))
    assert '***' in e1['request']
    _vibe.journal_append({'kind': 'vibe.step', 'run_id': 'r2', 'step': 'preview'}, base_dir=str(tmp_path))
    rows = _vibe.journal_read(base_dir=str(tmp_path))
    assert len(rows) == 2
    assert rows[0]['ts']
    assert len(_vibe.journal_read(run_id='r1', base_dir=str(tmp_path))) == 1
    assert _vibe.journal_read(run_id='nope', base_dir=str(tmp_path)) == []


def test_new_run_id_unique():
    ids = {_vibe.new_run_id() for _ in range(50)}
    assert len(ids) == 50


def test_confirmation_single_use_and_params_hash(tmp_path):
    mgr = _vibe.confirmation_manager(base_dir=str(tmp_path))
    c = mgr.create(_vibe.CONFIRMATION_PLUGIN, _vibe.CONFIRMATION_CAPABILITY,
                   {'run_id': 'r1', 'patch_id': 'p1', 'targets': ['main.py']}, 'critical', 'critical')
    assert c['id'] and c['expires_in'] == 900
    params = {'run_id': 'r1', 'patch_id': 'p1', 'targets': ['main.py']}
    assert mgr.consume(c['id'], _vibe.CONFIRMATION_PLUGIN, _vibe.CONFIRMATION_CAPABILITY,
                       'critical', 'critical', params)['id'] == c['id']
    with pytest.raises(Exception):
        mgr.consume(c['id'], _vibe.CONFIRMATION_PLUGIN, _vibe.CONFIRMATION_CAPABILITY,
                    'critical', 'critical', params)
    c2 = mgr.create(_vibe.CONFIRMATION_PLUGIN, _vibe.CONFIRMATION_CAPABILITY, params, 'critical', 'critical')
    with pytest.raises(Exception):
        mgr.consume(c2['id'], _vibe.CONFIRMATION_PLUGIN, _vibe.CONFIRMATION_CAPABILITY,
                    'critical', 'critical', {'run_id': 'r2', 'patch_id': 'p1', 'targets': ['main.py']})
