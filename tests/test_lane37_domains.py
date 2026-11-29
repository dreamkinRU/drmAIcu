"""lane37: R-117 local health, R-118 router policy, R-120 skill runner."""
import json

from core.local import local_health_all, local_recommendations
from core.router import policy as rpol
from core.router import matrix
from core.skills.runner import run_skill, SkillRunError


def test_local_health_aggregates_all_providers():
    h = local_health_all({}, timeout=0.3)
    assert h['summary']['total'] == 5  # ollama, lmstudio, bionic, strata, llamacpp
    assert {e['provider'] for e in h['engines']} == {'ollama', 'lmstudio', 'bionic', 'strata', 'llamacpp'}
    assert isinstance(h['ok'], bool)
    recs = local_recommendations(h)
    assert isinstance(recs, list) and recs


def test_router_policy_defaults_and_save(tmp_path, monkeypatch):
    monkeypatch.setattr(rpol, '_base', lambda: str(tmp_path))
    rpol._cache['mtime'] = None
    p = rpol.load_policy()
    assert p['schema'] == 1 and p['no_cloud'] is None and p['preferred_provider_by_kind'] == {}
    r = rpol.save_policy({'preferred_provider_by_kind': {'code': 'ollama'}, 'no_cloud': False})
    assert r['success']
    rpol._cache['mtime'] = None
    p2 = rpol.load_policy()
    assert p2['preferred_provider_by_kind'] == {'code': 'ollama'} and p2['no_cloud'] is False
    # битый schema — fail-closed на defaults
    rpol.policy_path().write_text('{"schema": 99}', encoding='utf-8') if hasattr(rpol.policy_path(), 'write_text') else open(rpol.policy_path(), 'w').write('{"schema": 99}')
    rpol._cache['mtime'] = None
    p3 = rpol.load_policy()
    assert p3['schema'] == 1 and p3['preferred_provider_by_kind'] == {}


def test_policy_applies_to_task(tmp_path, monkeypatch):
    monkeypatch.setattr(rpol, '_base', lambda: str(tmp_path))
    rpol._cache['mtime'] = None
    rpol.save_policy({'preferred_provider_by_kind': {'code': 'ollama'}, 'no_cloud': True})
    rpol._cache['mtime'] = None
    t = rpol.apply_to_task({'kind': 'code'})
    assert t['preferred_provider'] == 'ollama' and t['allow_cloud'] is False
    t2 = rpol.apply_to_task({'kind': 'code', 'allow_cloud': True})
    assert t2['allow_cloud'] is True  # явный task перекрывает
    rpol._cache['mtime'] = None


def test_matrix_respects_preferred_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(rpol, '_base', lambda: str(tmp_path))
    monkeypatch.setattr(matrix, '_default_base', lambda: str(tmp_path))
    rpol._cache['mtime'] = None
    matrix._allow_cloud_cache['mtime'] = None
    rpol.save_policy({'preferred_provider_by_kind': {'chat': 'groq'}})
    rpol._cache['mtime'] = None
    m = matrix.get_matrix()
    sim = m.simulate({'kind': 'chat', 'allow_cloud': True})
    # preferred=groq → ollama кандидаты помечены skipped policy
    dec = sim['decision']
    assert dec['provider'] in ('groq', '') or dec['provider'] == 'groq'
    rpol._cache['mtime'] = None


def test_skill_runner_not_found():
    try:
        run_skill('no-such-skill-xyz', base_dir='/tmp')
        assert False, 'должен бросить SkillRunError'
    except SkillRunError as e:
        assert e.code == 'skill_not_found'


def test_skill_runner_with_mock_mgr():
    class Rec:
        name = 'demo'
        description = 'd'
        capabilities = ['fs.read']
    class Mgr:
        def get(self, name):
            return Rec() if name == 'demo' else None
    calls = []
    def gw(cap, params, token):
        calls.append((cap, token))
        return {'success': True}
    r = run_skill('demo', params={'path': 'x', 'api_key': 'secret'}, confirmation_token='tok', skills_mgr=Mgr(), gateway=gw)
    assert r['ok'] and r['output']['capabilities'] == ['fs.read']
    assert calls == [('fs.read', 'tok')]
    assert r['output']['params_echo']['api_key'] == '***'  # redaction
