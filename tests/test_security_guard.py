# -*- coding: utf-8 -*-
"""R-014/R-015 (Lane C, SEC-01/SEC-02): централизованный loopback+Origin guard (api/shared.py, middleware в main.py), карта доверия /api/security/audit, redaction секретов в логах, SSRF-gate guards.validate_url, защита MD-endpoints."""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import main  # noqa: E402
import patch_engine as engine  # noqa: E402
from api import shared  # noqa: E402

GOOD = {'Origin': 'http://localhost:5173', 'Sec-Fetch-Site': 'same-site'}


@pytest.fixture()
def client():
    return TestClient(main.app, base_url='http://localhost:8080')


def test_mutating_api_requires_origin(client):
    r = client.post('/api/project/delete', json={'path': 'x.txt'})
    assert r.status_code == 403
    assert r.json()['code'] == 'origin_required'


def test_mutating_api_rejects_foreign_origin(client):
    r = client.post('/api/project/delete', json={'path': 'x.txt'},
                    headers={'Origin': 'https://attacker.example', 'Sec-Fetch-Site': 'cross-site'})
    assert r.status_code == 403
    assert r.json()['code'] in ('origin_rejected', 'cross_site_rejected')


def test_mutating_api_rejects_dns_rebinding_host(client):
    r = client.post('/api/project/delete', json={'path': 'x.txt'},
                    headers={'Origin': 'http://localhost:5173', 'Host': 'attacker.example:8080'})
    assert r.status_code == 403
    assert r.json()['code'] == 'host_rejected'


def test_mutating_api_allows_local_browser_origin(client):
    r = client.post('/api/project/delete', json={'path': 'definitely-missing.txt'}, headers=GOOD)
    assert r.status_code == 200
    assert r.json()['success'] is False and r.json()['error'] == 'not found'


def test_read_api_does_not_require_origin(client):
    r = client.get('/api/md/README.md')
    assert r.status_code == 200
    assert len(r.json().get('content', '')) > 100


def test_mutating_call_writes_redacted_audit_entry(client):
    shared.LOG.clear()
    client.post('/api/project/delete', json={'path': 'x.txt'},
                headers={'Origin': 'http://localhost:5173'})
    audit = [e for e in shared.LOG if 'API audit' in e['message']]
    assert audit and '/api/project/delete' in audit[-1]['message']
    assert audit[-1]['level'] == 'audit'


def test_security_audit_lists_mutating_api_with_guards(client):
    r = client.get('/api/security/audit')
    assert r.status_code == 200
    data = r.json()
    assert data['count'] == len(data['mutating_api']) and data['count'] > 5
    paths = {(e['path'], tuple(e['methods'])) for e in data['mutating_api']}
    assert ('/api/project/delete', ('POST',)) in paths
    assert ('/api/md/{name:path}', ('POST',)) in paths
    assert all(e['guard'] for e in data['mutating_api'])
    assert data['guard']['require_origin'] is True and data['guard']['loopback_only'] is True


def test_redact_text_strips_secrets():
    src = ('key=ghp_abc123 password=hunter2 Authorization: Bearer tok123 '
           'https://user:secret@example.com/x?access_token=zzz&ok=1 '
           '{"api_key": "abcdef", "note": "plain"}')
    out = shared.redact_text(src)
    for secret in ('ghp_abc123', 'hunter2', 'tok123', 'secret@example.com', 'zzz', 'abcdef'):
        assert secret not in out, secret
    assert '***' in out and 'ok=1' in out and 'plain' in out


def test_log_applies_redaction():
    shared.LOG.clear()
    shared.log('provider key token=supersecret123', 'INFO')
    assert 'supersecret123' not in shared.LOG[-1]['message']
    assert '***' in shared.LOG[-1]['message']


def test_ssrf_gate_blocks_metadata_private_with_allowlist_and_userinfo():
    from guards import validate_url
    assert validate_url('http://169.254.169.254/latest/meta-data')[0] is False
    assert validate_url('http://fe80::1/')[0] is False
    assert validate_url('http://user:pass@example.com/')[0] is False
    assert validate_url('ftp://example.com/x')[0] is False
    assert validate_url('http://10.0.0.5/', allowed_hosts={'example.com'})[0] is False
    assert validate_url('http://127.0.0.1:11434/', allowed_hosts={'api.mistral.ai'})[0] is False
    assert validate_url('http://localhost:11434/', allowed_hosts={'api.mistral.ai'})[0] is False
    ok, _ = validate_url('http://localhost:11434/api/tags')
    assert ok is True
    ok, _ = validate_url('https://api.mistral.ai/v1/models')
    assert ok is True


def test_md_post_requires_origin_and_writes_atomically(tmp_path, monkeypatch, client):
    monkeypatch.setattr(engine, 'BASE', str(tmp_path))
    (tmp_path / 'docs').mkdir()
    r = client.post('/api/md/docs/NEW.md', json={'content': '# new doc\n'})
    assert r.status_code == 403 and r.json()['code'] == 'origin_required'
    assert not (tmp_path / 'docs' / 'NEW.md').exists()
    r = client.post('/api/md/docs/NEW.md', json={'content': '# new doc\n'}, headers=GOOD)
    assert r.status_code == 200 and r.json()['success'] is True
    assert (tmp_path / 'docs' / 'NEW.md').read_text(encoding='utf-8') == '# new doc\n'
    assert not (tmp_path / 'docs' / 'NEW.md.tmp').exists()


def test_md_post_refuses_symlink_target(tmp_path, monkeypatch, client):
    monkeypatch.setattr(engine, 'BASE', str(tmp_path))
    (tmp_path / 'docs').mkdir()
    real = tmp_path / 'real.md'
    real.write_text('real\n', encoding='utf-8')
    try:
        os.symlink(str(real), str(tmp_path / 'docs' / 'LINK.md'))
    except (OSError, NotImplementedError):
        pytest.skip('symlink creation is unavailable on this platform')
    r = client.post('/api/md/docs/LINK.md', json={'content': 'clobber\n'}, headers=GOOD)
    assert r.status_code == 200 and r.json()['success'] is False
    assert 'symlink' in r.json()['error']
    assert real.read_text(encoding='utf-8') == 'real\n'


def test_md_post_rejects_non_md(client):
    r = client.post('/api/md/main.py', json={'content': 'x'}, headers=GOOD)
    assert r.status_code == 200 and r.json()['success'] is False
