# -*- coding: utf-8 -*-
"""5.1 Stage 2: SEC-006 (no raw params on disk/API) + SEC-007 (HMAC package signature).

Запуск: python -m pytest tests/test_5_1_stage2_security.py -q
"""
import hashlib
import hmac
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core.plugins.confirmations import ConfirmationManager  # noqa: E402
import core.sandbox as sb  # noqa: E402
from core.sandbox.policy import SandboxPolicy  # noqa: E402


class TestConfirmationsNoRawParamsOnDisk:
    def test_disk_has_no_params(self, tmp_path):
        path = str(tmp_path / 'confirmations.json')
        cm = ConfirmationManager(path=path)
        cm.create('plg', 'fs.write', {'content': 'SECRET-TOKEN-123'}, 'WRITE', 'default')
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        assert data['pending'], 'pending must be persisted'
        for item in data['pending']:
            assert 'params' not in item
            assert 'params_hash' in item
        assert 'SECRET-TOKEN-123' not in open(path, encoding='utf-8').read()

    def test_pending_api_has_no_params(self, tmp_path):
        cm = ConfirmationManager(path=str(tmp_path / 'c.json'))
        item = cm.create('plg', 'fs.write', {'pw': 'x'}, 'WRITE', 'default')
        assert item['params'] == {'pw': 'x'}  # in-memory — нужно для confirm()
        listed = cm.pending()
        assert listed and 'params' not in listed[0]
        # consume по-прежнему сверяет params_hash
        cm.consume(item['id'], 'plg', 'fs.write', 'WRITE', 'default', {'pw': 'x'})


class TestVerifyPackageSignature:
    def _make_pkg(self, tmp_path, signer='drmAIcu-release', key=None, sign=True):
        p = tmp_path / 'pkg.py'
        p.write_text('print(1)', encoding='utf-8')
        digest = sb._hash_file(str(p))
        lines = [signer]
        if sign and key:
            sig = hmac.new(bytes.fromhex(key), digest.encode(), hashlib.sha256).hexdigest()
            lines.append('hmac-sha256:' + sig)
        (tmp_path / 'pkg.py.sig').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        return str(p), digest

    def test_valid_signature_accepted(self, tmp_path, monkeypatch):
        key = 'ab' * 32
        p, _ = self._make_pkg(tmp_path, key=key)
        policy = SandboxPolicy({'trusted_signers': ['drmAIcu-release'], 'require_signature': True})
        monkeypatch.setattr(sb, '_load_signing_keys', lambda pol: {'drmAIcu-release': key})
        from core.sandbox import policy as pol_mod
        monkeypatch.setattr(pol_mod, 'load_policy', lambda *a, **k: policy)
        r = sb.verify_package(p)
        assert r['ok'] is True

    def test_bad_signature_fail_closed(self, tmp_path, monkeypatch):
        key = 'ab' * 32
        p, _ = self._make_pkg(tmp_path, key='cd' * 32)  # подписано другим ключом
        policy = SandboxPolicy({'trusted_signers': ['drmAIcu-release'], 'require_signature': True})
        monkeypatch.setattr(sb, '_load_signing_keys', lambda pol: {'drmAIcu-release': key})
        from core.sandbox import policy as pol_mod
        monkeypatch.setattr(pol_mod, 'load_policy', lambda *a, **k: policy)
        r = sb.verify_package(p)
        assert r['ok'] is False and 'signature' in r['reason']

    def test_require_signature_unsigned_fail_closed(self, tmp_path, monkeypatch):
        p = tmp_path / 'pkg.py'
        p.write_text('x', encoding='utf-8')
        (tmp_path / 'pkg.py.sig').write_text('drmAIcu-release\n', encoding='utf-8')
        policy = SandboxPolicy({'trusted_signers': ['drmAIcu-release'], 'require_signature': True})
        from core.sandbox import policy as pol_mod
        monkeypatch.setattr(pol_mod, 'load_policy', lambda *a, **k: policy)
        r = sb.verify_package(str(p))
        assert r['ok'] is False and 'require_signature' in r['reason']


class TestSigningKeysDefaultPath:
    def test_default_path_resolves_to_repo_data_sandbox(self, tmp_path, monkeypatch):
        # регрессия: раньше двойной dirname от core/sandbox/__init__.py давал <repo>/core/data/...
        keys_file = tmp_path / 'signing_keys.json'
        keys_file.write_text(json.dumps({'keys': {'drmAIcu-release': 'ab' * 32}}), encoding='utf-8')
        policy = SandboxPolicy({'signing_keys_path': str(keys_file)})
        keys = sb._load_signing_keys(policy)
        assert keys == {'drmAIcu-release': 'ab' * 32}
        # регрессия: дефолт (без signing_keys_path) должен резолвиться в <repo>/data/sandbox/signing_keys.json,
        # а не в <repo>/core/data/... (двойной dirname от core/sandbox/__init__.py)
        orig_open = open
        seen = {}
        def spy_open(p, *a, **k):
            seen['path'] = p
            return orig_open(p, *a, **k)
        monkeypatch.setattr('builtins.open', spy_open)
        sb._load_signing_keys(SandboxPolicy({}))
        expected = os.path.join(BASE, 'data', 'sandbox', 'signing_keys.json')
        assert os.path.normpath(seen['path']) == os.path.normpath(expected)
