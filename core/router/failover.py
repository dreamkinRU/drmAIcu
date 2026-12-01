# -*- coding: utf-8 -*-
"""core.router.failover — R-052 / LLM-ROUTER-03: failover-цепочка local -> cloud free -> cloud paid.

ADR-12/ADR-16, §5.2/§12.1 ROADMAP_CONSOLIDATED (issue #109, lane4 FAILOVER Phase C):
- цепочка local -> cloud free -> cloud paid; cloud paid — ТОЛЬКО явный opt-in (consent, по умолчанию ВЫКЛ);
- переключение по цепочке — ТОЛЬКО по quota 429 (R-053, см. triggers.py); никаких эвристик;
- circuit breaker per hop: cooldown 60 с, max_hops 3;
- видимый журнал переключений (data/router/journal.jsonl, redaction SEC-02) + события core/obs
  с correlation IDs (OBS-01);
- поверх контрактов параллельной lane4 ROUTER (issue #108): matrix.lookup/record_result и
  quota.remaining/consume импортируются лениво и опционально — ветка работает и до их мерджа.

Безопасность: все исходящие URL — через guards.validate_url (SSRF, SEC-01); ключи — ТОЛЬКО env /
OS credential store, никогда не в data/router/ (keys/ — в .gitignore); redaction во всех журналах (SEC-02).
Модуль stdlib-only на import (requests — лениво внутри live-вызова).

R-091 (lane20 FALLBACK-CHAIN, issue #145, §8.6): авто-цепочка local (Ollama/LM Studio/BIONIC/STRATA)
-> cloud-A -> cloud-B. Триггеры: quota 429 на любом hop (ADR-12 §12.1) + для local-hop
`local_unavailable` (health) и `timeout` — opt-in политикой `local_switch_triggers`
(дефолт — строгий 429-only). ADR-09: `allow_cloud=false` — cloud вне цепочки, цепочка не участвует
в cloud (приоритет task.allow_cloud -> config.json -> settings.json). Pre-flight health локальных hop —
`health_check: true`. Политика настраивается: `chain_order` (порядок провайдеров), `max_hops`, `cooldown_sec`;
дефолт — из продукта (каталог providers.json + DEFAULT_CONFIG). Каждый hop — событие OBS-01
(router.failover.*, correlation_id) + journal + счётчики router.*.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timezone

from guards import atomic_write_json, validate_url

from . import ROUTER_DIR, CONFIG_PATH, CONSENT_PATH, JOURNAL_PATH, CATALOG_PATH
from . import triggers
from .triggers import ProviderError

#: settings.json продукта (ADR-09 allow_cloud; runtime, в .gitignore). Тесты монтируют в tmp_path.
SETTINGS_PATH = os.path.join(os.path.dirname(os.path.dirname(ROUTER_DIR)), 'settings.json')

MAX_JOURNAL_BYTES = 5 * 1024 * 1024
MAX_JOURNAL_READ = 500

TIER_LOCAL = 'local'
TIER_CLOUD_FREE = 'cloud_free'
TIER_CLOUD_PAID = 'cloud_paid'

DEFAULT_CONFIG = {
    'cooldown_sec': 60,
    'max_hops': 3,
    'cloud_free_enabled': True,
    'paid_opt_in': False,
    # R-091 (lane20, issue #145): политика авто-цепочки local -> cloud-A -> cloud-B.
    'allow_cloud': True,          # ADR-09: task['allow_cloud'] / config.json / settings.json имеют приоритет; дефолт — legacy-цепочка с cloud free
    'local_switch_triggers': [],  # opt-in: ['local_unavailable', 'timeout'] для local-hop; cloud — только 429 (ADR-12)
    'chain_order': [],            # порядок провайдеров цепочки ('provider' или 'provider:model'); пусто — каталог + matrix primary
    'health_check': False,        # pre-flight health локальных hop (при DOWN hop пропускается, skip_health)
}

DEFAULT_CONSENT = {'enabled': False, 'note': '', 'at': ''}

_SECRET_KEY_RE = re.compile(r'(?i)(password|passwd|token|secret|api[_-]?key|authorization|credential)')

_lock = threading.RLock()

# Пути импортированы из пакета на уровне модуля — тесты монтируют их в tmp_path (как core/voice/store).


def _redact(value):
    try:
        from api.shared import redact_text
        return redact_text(value)
    except Exception:
        return _SECRET_KEY_RE.sub('***', str(value or ''))


def redact_obj(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, str):
                out[key] = '***' if _SECRET_KEY_RE.search(key) else _redact(v)
            else:
                out[key] = redact_obj(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return _redact(obj)
    return obj


def _privacy_active():
    """R-099 (lane29 PRIVACY, issue #159): privacy_mode=ON -> все внешние (non-local) вызовы запрещены fail-closed (core/privacy.py)."""
    try:
        from core import privacy as _priv
        return bool(_priv.is_enabled())
    except Exception:
        return False


def _ts_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, (dict, list)) else default
    except Exception:
        return default


def load_catalog():
    """Каталог провайдеров/моделей (seed data/router/providers.json, tracked в git)."""
    cat = _read_json(CATALOG_PATH, None)
    if not isinstance(cat, dict) or not isinstance(cat.get('providers'), dict):
        return {'schema_version': 1, 'providers': {}}
    return cat


def load_config():
    cfg = _read_json(CONFIG_PATH, {})
    out = dict(DEFAULT_CONFIG)
    if isinstance(cfg, dict):
        for k in DEFAULT_CONFIG:
            if k in cfg:
                out[k] = cfg[k]
    try:
        out['cooldown_sec'] = max(1, int(out['cooldown_sec']))
        out['max_hops'] = max(1, min(10, int(out['max_hops'])))
    except (TypeError, ValueError):
        out['cooldown_sec'] = DEFAULT_CONFIG['cooldown_sec']
        out['max_hops'] = DEFAULT_CONFIG['max_hops']
    out['cloud_free_enabled'] = bool(out['cloud_free_enabled'])
    out['paid_opt_in'] = bool(out['paid_opt_in'])
    out['allow_cloud'] = bool(out.get('allow_cloud', True))
    out['local_switch_triggers'] = _clean_local_triggers(out.get('local_switch_triggers'))
    co = out.get('chain_order')
    out['chain_order'] = [str(x) for x in co if str(x)] if isinstance(co, (list, tuple)) else []
    out['health_check'] = bool(out.get('health_check', False))
    return out


def _clean_local_triggers(value):
    """Whitelist local-триггеров R-091 (только известные triggers.LOCAL_SWITCH_TRIGGERS)."""
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(t) for t in value if str(t) in triggers.LOCAL_SWITCH_TRIGGERS]


def save_config(updates):
    """Мутирующая запись config.json (atomic, fail-closed через guards.atomic_write_json). Только whitelist-ключи."""
    cfg = load_config()
    if isinstance(updates, dict):
        for k in ('cooldown_sec', 'max_hops', 'cloud_free_enabled', 'paid_opt_in',
                  'allow_cloud', 'local_switch_triggers', 'chain_order', 'health_check'):
            if k in updates:
                cfg[k] = updates[k]
    with _lock:
        atomic_write_json(CONFIG_PATH, cfg)
    return load_config()


def get_consent():
    """Явное согласие на cloud paid (opt-in). По умолчанию ВЫКЛ (ADR-12/ADR-16: нет silent fallback на paid)."""
    c = _read_json(CONSENT_PATH, {})
    if not isinstance(c, dict):
        c = {}
    return {'enabled': bool(c.get('enabled')), 'note': str(c.get('note') or ''), 'at': str(c.get('at') or '')}


def set_consent(enabled, note='', correlation_id=''):
    """POST /api/failover/paid-consent: явный opt-in/opt-out cloud paid. Пишется в consent.json + journal + OBS."""
    consent = {'enabled': bool(enabled), 'note': str(note or '')[:500], 'at': _ts_now()}
    with _lock:
        atomic_write_json(CONSENT_PATH, consent)
    cfg = load_config()
    if cfg.get('paid_opt_in') != consent['enabled']:
        save_config({'paid_opt_in': consent['enabled']})
    try:
        from core import obs as _obs
        _obs.inc('router.consent', amount=1, enabled='on' if consent['enabled'] else 'off')
        _obs.emit('router.consent', 'cloud paid opt-in %s' % ('ON' if consent['enabled'] else 'OFF'),
                  level='warning' if consent['enabled'] else 'info', correlation_id=correlation_id,
                  enabled=consent['enabled'], note=consent['note'])
    except Exception:
        pass
    journal_append({'kind': 'consent', 'correlation_id': correlation_id,
                    'paid_enabled': consent['enabled'], 'note': consent['note']})
    return consent


def journal_append(entry):
    """append-only JSONL journal переключений (redaction SEC-02, cap по байтам)."""
    with _lock:
        os.makedirs(os.path.dirname(JOURNAL_PATH) or '.', exist_ok=True)
        row = {'ts': _ts_now()}
        row.update(redact_obj(dict(entry or {})))
        line = json.dumps(row, ensure_ascii=False, default=str)
        try:
            if os.path.exists(JOURNAL_PATH) and os.path.getsize(JOURNAL_PATH) > MAX_JOURNAL_BYTES:
                with open(JOURNAL_PATH, 'r', encoding='utf-8', errors='replace') as f:
                    lines = f.read().splitlines()
                keep = lines[len(lines) // 2:]
                with open(JOURNAL_PATH, 'w', encoding='utf-8', newline='') as f:
                    f.write('\n'.join(keep) + ('\n' if keep else ''))
        except OSError:
            pass
        with open(JOURNAL_PATH, 'a', encoding='utf-8', newline='') as f:
            f.write(line + '\n')
    return row


def journal_read(limit=50):
    try:
        limit = max(1, min(int(limit), MAX_JOURNAL_READ))
    except (TypeError, ValueError):
        limit = 50
    try:
        with open(JOURNAL_PATH, 'r', encoding='utf-8', errors='replace') as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return []
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def resolve_api_key(provider):
    """API-ключ провайдера — ТОЛЬКО env (DRMAICU_<PROVIDER>_API_KEY) или OS credential store (keyring, lazy).

    Никогда не читается из data/router/keys/ в git и не попадает в journal/obs (redaction SEC-02)."""
    pid = str(provider or '').strip().lower().replace('-', '_')
    env_name = 'DRMAICU_%s_API_KEY' % pid.upper()
    val = os.environ.get(env_name, '')
    if val:
        return val
    try:
        import keyring  # опциональная зависимость; нет — нет и ключа
        got = keyring.get_password('drmAIcu', 'provider:%s' % pid)
        return got or ''
    except Exception:
        return ''


def guarded_base_url(url):
    """SSRF-gate (SEC-01) для исходящего URL провайдера: (ok, reason). R-099: privacy_mode=ON -> только loopback (fail-closed)."""
    ok, why = validate_url(str(url or ''))
    if not ok:
        return ok, why
    if _privacy_active():
        try:
            from core import privacy as _priv
            ok2, why2 = _priv.check_url_external(str(url or ''))
        except Exception:
            ok2, why2 = True, ''
        if not ok2:
            return False, why2
    return True, ''


def _matrix_lookup(task):
    """Ленивый вызов matrix.lookup(task) параллельной lane4 ROUTER (issue #108); None, если модуля ещё нет."""
    try:
        from . import matrix
        fn = getattr(matrix, 'lookup', None)
        if callable(fn):
            r = fn(task if isinstance(task, dict) else {})
            if isinstance(r, dict) and r.get('provider') and r.get('model'):
                return r
    except Exception:
        pass
    return None


def _matrix_record_result(task, hop, ok, latency_ms, tokens=0):
    try:
        from . import matrix
        fn = getattr(matrix, 'record_result', None)
        if callable(fn):
            fn(task if isinstance(task, dict) else {}, hop.get('model'), bool(ok), float(latency_ms or 0), int(tokens or 0))
    except Exception:
        pass


def _quota_remaining(provider):
    """Ленивый quota.remaining(provider) (lane4 ROUTER, R-051); None, если модуля ещё нет."""
    try:
        from . import quota
        fn = getattr(quota, 'remaining', None)
        if callable(fn):
            return fn(provider)
    except Exception:
        pass
    return None


def _quota_consume(provider, tokens, cost_usd=0.0):
    try:
        from . import quota
        fn = getattr(quota, 'consume', None)
        if callable(fn):
            return fn(provider, int(tokens or 0), float(cost_usd or 0.0))
    except Exception:
        pass
    return None


def _ledger_record_usage(hop, task, correlation_id=''):
    """R-171 (lane48, issue #197): запись usage в quota-ledger (core/quota) после каждого успешного ответа.

    Fail-open: ошибка ledger НЕ роняет failover-цепочку."""
    try:
        from core.quota import get_ledger
        tokens = 0
        usage = task.get('usage') if isinstance(task.get('usage'), dict) else None
        if usage:
            tokens = int(usage.get('total_tokens') or usage.get('tokens') or 0)
        if not tokens:
            tokens = int(task.get('tokens', 0) or 0)
        get_ledger().record_usage(str(hop.get('provider', '')), str(hop.get('model', '')),
                                  tokens=tokens, requests=1, correlation_id=correlation_id)
    except Exception:
        pass


def _ledger_record_rate_limit(hop, rate_limit, trigger, correlation_id=''):
    """R-171 (lane48, issue #197): 429/Retry-After -> счётчик + cooldown в quota-ledger. Fail-open."""
    try:
        from core.quota import get_ledger
        ra = None
        if isinstance(rate_limit, dict):
            ra = rate_limit.get('retry_after_sec')
        get_ledger().record_rate_limit(str(hop.get('provider', '')), str(hop.get('model', '')),
                                       retry_after_sec=ra, reason=str(trigger or 'quota_429'),
                                       correlation_id=correlation_id)
    except Exception:
        pass


def _obs_emit(event, message, level='info', correlation_id='', **fields):
    try:
        from core import obs as _obs
        return _obs.emit(event, message, level=level, correlation_id=correlation_id, **fields)
    except Exception:
        return None


def _obs_inc(name, amount=1, **labels):
    try:
        from core import obs as _obs
        return _obs.inc(name, amount=amount, **labels)
    except Exception:
        return None


def _obs_gauge(name, value):
    try:
        from core import obs as _obs
        return _obs.gauge(name, value)
    except Exception:
        return None


class CircuitBreaker:
    """Circuit breaker per hop (provider:model): open после quota-429, cooldown_sec (по умолчанию 60 с)."""

    def __init__(self, cooldown_sec=60, now=None):
        self.cooldown_sec = max(1, int(cooldown_sec))
        self._now = now or time.time
        self._state = {}
        self._lock = threading.RLock()

    @staticmethod
    def key(hop):
        return '%s:%s' % (hop.get('provider', ''), hop.get('model', ''))

    def state(self, hop):
        """'closed' | 'open' (в cooldown). После cooldown hop снова доступен (half-open: одна попытка)."""
        with self._lock:
            st = self._state.get(self.key(hop))
            if not st:
                return 'closed'
            if self._now() < st.get('until', 0):
                return 'open'
            return 'closed'

    def until(self, hop):
        with self._lock:
            st = self._state.get(self.key(hop)) or {}
            return st.get('until', 0)

    def trip(self, hop, trigger='quota_429'):
        with self._lock:
            k = self.key(hop)
            st = self._state.get(k) or {'trips': 0}
            st['trips'] = int(st.get('trips', 0)) + 1
            st['opened_at'] = self._now()
            st['until'] = self._now() + self.cooldown_sec
            st['last_trigger'] = str(trigger or '')
            self._state[k] = st
            return st

    def reset(self, hop=None):
        with self._lock:
            if hop is None:
                self._state.clear()
            else:
                self._state.pop(self.key(hop), None)

    def snapshot(self):
        with self._lock:
            now = self._now()
            return {k: {'state': 'open' if now < v.get('until', 0) else 'closed',
                        'trips': v.get('trips', 0), 'until': v.get('until', 0),
                        'last_trigger': v.get('last_trigger', '')}
                    for k, v in self._state.items()}


class FailoverRouter:
    """R-052: цепочка local -> cloud free -> cloud paid, переключение ТОЛЬКО по 429, breaker + журнал + OBS."""

    def __init__(self, config=None, catalog=None, now=None, probe=None):
        self._cfg = dict(DEFAULT_CONFIG)
        if isinstance(config, dict):
            self._cfg.update({k: v for k, v in config.items() if k in DEFAULT_CONFIG})
        self._catalog = catalog
        self._probe = probe  # R-091: инъектируемый health-probe (тесты); None — ленивый дефолт (providers_profile.probe)
        self._now = now or time.time
        self._cfg = self._effective_config(self._cfg)
        self.breaker = CircuitBreaker(cooldown_sec=self._cfg['cooldown_sec'], now=self._now)

    @staticmethod
    def _effective_config(base):
        """base (constructor) + config.json на диске (если есть) + валидация. Диск переопределяет base по whitelist-ключам."""
        cfg = dict(base or DEFAULT_CONFIG)
        disk = _read_json(CONFIG_PATH, None)
        if isinstance(disk, dict):
            for k in DEFAULT_CONFIG:
                if k in disk:
                    cfg[k] = disk[k]
        try:
            cfg['cooldown_sec'] = max(1, int(cfg['cooldown_sec']))
            cfg['max_hops'] = max(1, min(10, int(cfg['max_hops'])))
        except (TypeError, ValueError):
            cfg['cooldown_sec'] = DEFAULT_CONFIG['cooldown_sec']
            cfg['max_hops'] = DEFAULT_CONFIG['max_hops']
        cfg['cloud_free_enabled'] = bool(cfg['cloud_free_enabled'])
        cfg['paid_opt_in'] = bool(cfg['paid_opt_in'])
        cfg['allow_cloud'] = bool(cfg.get('allow_cloud', True))
        cfg['local_switch_triggers'] = _clean_local_triggers(cfg.get('local_switch_triggers'))
        co = cfg.get('chain_order')
        cfg['chain_order'] = [str(x) for x in co if str(x)] if isinstance(co, (list, tuple)) else []
        cfg['health_check'] = bool(cfg.get('health_check', False))
        return cfg

    # --- цепочка ---------------------------------------------------------

    def _allow_cloud(self, task=None):
        """
        R-091 / ADR-09: allow_cloud opt-in — без него цепочка не участвует в cloud (только local hops).
        Приоритет: task['allow_cloud'] -> data/router/config.json['allow_cloud'] -> settings.json['allow_cloud']
        -> дефолт (legacy lane4: cloud free в цепочке). В продукте settings.json пишет allow_cloud UI-тогглом ProvidersTab.
        """
        if isinstance(task, dict) and 'allow_cloud' in task:
            return bool(task['allow_cloud'])
        disk = _read_json(CONFIG_PATH, {})
        if isinstance(disk, dict) and 'allow_cloud' in disk:
            return bool(disk['allow_cloud'])
        st = _read_json(SETTINGS_PATH, {})
        if isinstance(st, dict) and 'allow_cloud' in st:
            return bool(st['allow_cloud'])
        return bool(self._cfg.get('allow_cloud', True))

    def _health_probe(self, hop):
        """
        R-091: pre-flight health локального hop (включается политикой health_check=true).
        probe инъектируется конструктором (тесты); дефолт — providers_profile.probe_provider
        (SSRF-guard validate_url; loopback/private ок). Fail-open: нет base_url / probe недоступен — hop НЕ пропускается.
        """
        if callable(self._probe):
            try:
                res = self._probe(hop)
                return res if isinstance(res, dict) else {'ok': True}
            except Exception as e:
                return {'ok': True, 'error': 'probe error: %s — fail-open' % type(e).__name__}
        pid = str(hop.get('provider') or '')
        cat = self._catalog if self._catalog is not None else load_catalog()
        pinfo = (cat.get('providers') or {}).get(pid) if isinstance(cat, dict) else {}
        pinfo = pinfo if isinstance(pinfo, dict) else {}
        base = str(pinfo.get('base_url_default') or '')
        settings = _read_json(SETTINGS_PATH, {})
        url_key = {'ollama': 'ollama_url', 'lmstudio': 'lmstudio_url', 'bionic': 'bionic_url', 'strata': 'strata_url', 'llamacpp': 'llamacpp_url'}.get(pid)  # lane32 R-073
        if isinstance(settings, dict) and url_key and settings.get(url_key):
            base = str(settings[url_key])
        if not base:
            return {'ok': True, 'skipped': 'no base_url — fail-open'}
        ok, why = guarded_base_url(base)
        if not ok:
            return {'ok': False, 'error': 'URL отклонён SSRF-gate: ' + why}
        cfg = settings if isinstance(settings, dict) else {}
        try:
            from core import providers_profile as _pp
            return _pp.probe_provider(cfg, pid, timeout=2.0)
        except Exception:
            try:
                from . import matrix
                return matrix.probe_local_models(base, timeout=2.0)
            except Exception:
                return {'ok': True, 'skipped': 'probe unavailable — fail-open'}

    def _catalog_hops(self, paid_allowed, allow_cloud=True):
        cat = self._catalog if self._catalog is not None else load_catalog()
        providers = cat.get('providers') if isinstance(cat, dict) else None
        hops, excluded = [], []
        if not isinstance(providers, dict):
            return hops, excluded
        for pid, pinfo in providers.items():
            if not isinstance(pinfo, dict):
                continue
            base_tier = pinfo.get('tier') or TIER_LOCAL
            for m in pinfo.get('models', []) or []:
                if not isinstance(m, dict):
                    continue
                model = str(m.get('model') or '')
                if base_tier == TIER_LOCAL:
                    tier = TIER_LOCAL  # model '' — default model локального сервера (см. agent_engine._resolve_default_model)
                else:
                    if not model:
                        continue
                    tier = TIER_CLOUD_FREE if m.get('free', True) else TIER_CLOUD_PAID
                hop = {'provider': pid, 'model': model, 'tier': tier}
                if tier != TIER_LOCAL and _privacy_active():
                    # R-099 (lane29, issue #159): privacy_mode=ON — cloud hop исключён из цепочки fail-closed
                    excluded.append(dict(hop, reason='R-099 privacy_mode=ON: внешний вызов запрещён fail-closed (lane29 issue #159) — hop вне цепочки'))
                    continue
                if tier != TIER_LOCAL and not allow_cloud:
                    excluded.append(dict(hop, reason='ADR-09: allow_cloud=false — cloud вне цепочки (opt-in); цепочка не участвует в cloud (R-091)'))
                    continue
                if tier == TIER_CLOUD_PAID and not paid_allowed:
                    excluded.append(dict(hop, reason='cloud paid: opt-in consent ВЫКЛ (по умолчанию; ADR-12/ADR-16 — нет silent fallback на paid)'))
                    continue
                if tier == TIER_CLOUD_FREE and not self._cfg.get('cloud_free_enabled', True):
                    excluded.append(dict(hop, reason='cloud free отключён в config.json'))
                    continue
                if tier == TIER_LOCAL:
                    hop['reason'] = 'local-first (ADR-09 §2): локальные ресурсы первыми, никакой автоматики внутри local'
                elif tier == TIER_CLOUD_FREE:
                    hop['reason'] = 'cloud free tier (ADR-16): quota 429 на предыдущем hop -> следующий'
                else:
                    hop['reason'] = 'cloud paid: ТОЛЬКО при явном opt-in (consent.json, POST /api/failover/paid-consent)'
                hops.append(hop)
        return hops, excluded

    def build_chain(self, task=None, include_paid=None, allow_cloud=None):
        """Упорядоченная цепочка hops + excluded. include_paid=None -> по consent; иначе override для explain."""
        self._cfg = self._effective_config(self._cfg)
        consent = get_consent()
        paid_allowed = consent['enabled'] if include_paid is None else bool(include_paid)
        if allow_cloud is None:
            allow_cloud = self._allow_cloud(task)  # R-091/ADR-09: false — cloud вне цепочки
        hops, excluded = self._catalog_hops(paid_allowed, allow_cloud=allow_cloud)
        primary = _matrix_lookup(task)
        order = [str(x) for x in (self._cfg.get('chain_order') or []) if str(x)]
        if order:
            # R-091: настраиваемый порядок провайдеров ('provider' или 'provider:model'); stable-sort, не перечисленные — после
            def _rank(h):
                hkey = '%s:%s' % (h.get('provider', ''), h.get('model', ''))
                for i, item in enumerate(order):
                    if item == hkey or item == str(h.get('provider', '')):
                        return (0, i)
                return (1, 0)
            hops = sorted(hops, key=_rank)
        elif primary:
            ph = {'provider': str(primary.get('provider')), 'model': str(primary.get('model')),
                  'tier': next((h['tier'] for h in hops if h['provider'] == primary.get('provider') and h['model'] == primary.get('model')), TIER_LOCAL),
                  'reason': 'matrix.lookup (R-050, lane4 ROUTER): %s; latency_ms=%s' % (primary.get('reason', ''), primary.get('latency_ms', ''))}
            hops = [h for h in hops if not (h['provider'] == ph['provider'] and h['model'] == ph['model'])]
            hops.insert(0, ph)
        return hops, excluded, primary

    # --- запуск ----------------------------------------------------------

    def run(self, task=None, call=None, correlation_id=''):
        """Прогон запроса по цепочке. call(hop, task) -> str (или бросает ProviderError).

        Переключение на следующий hop — ТОЛЬКО при триггере quota 429 (R-053); breaker (cooldown),
        max_hops. Все попытки — в journal + OBS (correlation_id)."""
        task = task if isinstance(task, dict) else {}
        if not callable(call):
            raise ValueError('call(hop, task) required')
        cid = correlation_id or ''
        cfg = self._effective_config(self._cfg)
        self._cfg = cfg
        self.breaker.cooldown_sec = self._cfg['cooldown_sec']
        max_hops = self._cfg['max_hops']
        chain, excluded, primary = self.build_chain(task)
        _obs_gauge('router.chain.len', len(chain))
        _obs_inc('router.runs')
        attempts = []
        used = 0
        for idx, hop in enumerate(chain):
            if used >= max_hops:
                break
            if hop.get('tier') != TIER_LOCAL and _privacy_active():
                # R-099 (lane29, issue #159): privacy_mode=ON — внешний hop блокируется ДО сети, journal + OBS
                pkey = CircuitBreaker.key(hop)
                attempts.append({'hop': dict(hop), 'skipped': 'privacy_blocked'})
                _obs_inc('router.privacy.blocked', provider=hop.get('provider', ''), tier=hop.get('tier', ''))
                _obs_emit('router.failover.privacy_block', 'privacy_mode=ON: внешний hop %s заблокирован ДО сети (R-099, lane29 issue #159)' % pkey,
                          level='warning', correlation_id=cid, hop=pkey, tier=hop.get('tier'))
                journal_append({'kind': 'privacy_blocked', 'correlation_id': cid, 'hop': pkey, 'tier': hop.get('tier')})
                continue
            key = CircuitBreaker.key(hop)
            bstate = self.breaker.state(hop)
            if bstate == 'open':
                att = {'hop': dict(hop), 'skipped': 'breaker_open', 'breaker_until': self.breaker.until(hop)}
                attempts.append(att)
                _obs_inc('router.breaker.skipped', provider=hop.get('provider', ''), tier=hop.get('tier', ''))
                _obs_emit('router.failover.skip', 'breaker open (cooldown) для %s — hop пропущен' % key,
                          level='warning', correlation_id=cid, hop=key, breaker_until=att['breaker_until'])
                journal_append({'kind': 'skip_breaker', 'correlation_id': cid, 'hop': key,
                                'breaker_until': att['breaker_until'], 'tier': hop.get('tier')})
                continue
            if cfg.get('health_check') and hop.get('tier') == TIER_LOCAL:
                # R-091: pre-flight health локального hop; DOWN — пропуск (не считается в max_hops), journal + OBS
                hres = self._health_probe(hop) or {}
                if not hres.get('ok'):
                    herr = str(hres.get('error') or '')[:200]
                    attempts.append({'hop': dict(hop), 'skipped': 'health_down', 'health_error': herr})
                    _obs_inc('router.health.skipped', provider=hop.get('provider', ''), tier=TIER_LOCAL)
                    _obs_emit('router.failover.skip_health', 'health DOWN: %s — hop пропущен (health_check, R-091)' % key,
                              level='warning', correlation_id=cid, hop=key, error=herr)
                    journal_append({'kind': 'skip_health', 'correlation_id': cid, 'hop': key, 'tier': hop.get('tier'), 'error': herr})
                    continue
            used += 1
            t0 = time.perf_counter()
            ok = False
            err = None
            result = None
            try:
                result = call(hop, task)
                ok = True
            except ProviderError as e:
                err = e
            except Exception as e:
                err = ProviderError(str(e), kind='abort')
            latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            trigger = None
            switch = False
            if err is not None:
                # R-091: 429 — любой hop (ADR-12); local-hop + local_switch_triggers -> timeout/local_unavailable
                trigger = triggers.classify_hop_error(hop.get('tier'), status_code=err.status_code, message=err.message,
                                                      headers=err.headers, kind=err.kind)
                active_local = set(cfg.get('local_switch_triggers') or []) & set(triggers.LOCAL_SWITCH_TRIGGERS)
                switch = trigger is not None and (trigger in triggers.SWITCH_TRIGGERS or
                                                  (hop.get('tier') == TIER_LOCAL and trigger in active_local))
            _matrix_record_result(task, hop, ok, latency_ms)
            att = {'hop': dict(hop), 'ok': ok, 'latency_ms': latency_ms,
                   'status_code': err.status_code if err else None,
                   'kind': err.kind if err else None,
                   'trigger': trigger if switch else None,
                   'rate_limit': triggers.parse_rate_limit_headers(err.headers) if err else None}
            attempts.append(att)
            _obs_inc('router.hops', provider=hop.get('provider', ''), tier=hop.get('tier', ''), ok='1' if ok else '0')
            if ok:
                _obs_gauge('router.last_latency_ms', latency_ms)
                _obs_emit('router.failover.hop', 'hop OK: %s (%s)' % (key, hop.get('tier')), correlation_id=cid,
                          hop=key, tier=hop.get('tier'), latency_ms=latency_ms, attempt=used)
                journal_append({'kind': 'hop_ok', 'correlation_id': cid, 'hop': key, 'tier': hop.get('tier'),
                                'latency_ms': latency_ms, 'attempt': used})
                _quota_consume(hop.get('provider', ''), tokens=task.get('tokens', 0) or 0)
                _ledger_record_usage(hop, task, correlation_id=cid)
                return {'success': True, 'hop': dict(hop), 'result': result, 'attempts': attempts,
                        'hops_used': used, 'correlation_id': cid, 'chain_len': len(chain)}
            if switch:
                self.breaker.trip(hop, trigger=trigger)
                _ledger_record_rate_limit(hop, att.get('rate_limit'), trigger, correlation_id=cid)
                _obs_inc('router.switches', provider=hop.get('provider', ''), tier=hop.get('tier', ''))
                _obs_inc('router.breaker.trips', provider=hop.get('provider', ''))
                if trigger in triggers.LOCAL_SWITCH_TRIGGERS:
                    _obs_inc('router.local_switches', trigger=trigger, provider=hop.get('provider', ''))
                nxt = chain[idx + 1] if idx + 1 < len(chain) else None
                _obs_emit('router.failover.switch', '%s на %s -> breaker open (cooldown %s с), следующий hop: %s' % (triggers.describe_trigger(trigger) or str(trigger),
                    key, self.breaker.cooldown_sec, CircuitBreaker.key(nxt) if nxt else 'нет (конец цепочки)'),
                    level='warning', correlation_id=cid, from_hop=key,
                    to_hop=CircuitBreaker.key(nxt) if nxt else None, trigger=trigger,
                    rate_limit=att['rate_limit'])
                journal_append({'kind': 'switch', 'correlation_id': cid, 'from': key, 'tier': hop.get('tier'),
                                'trigger': trigger, 'to': CircuitBreaker.key(nxt) if nxt else None,
                                'rate_limit': att['rate_limit'], 'cooldown_sec': self.breaker.cooldown_sec,
                                'attempt': used})
                continue
            _obs_inc('router.non_trigger_failures', provider=hop.get('provider', ''), kind=att['kind'] or 'unknown')
            _obs_emit('router.failover.no_switch', 'ошибка %s (status=%s) на %s — НЕ 429, переключения НЕТ (ADR-12 §12.1, 429-only)' % (
                att['kind'], att['status_code'], key), level='error', correlation_id=cid, hop=key,
                status_code=att['status_code'], error_kind=att['kind'])
            journal_append({'kind': 'no_switch', 'correlation_id': cid, 'hop': key, 'tier': hop.get('tier'),
                            'status_code': att['status_code'], 'error_kind': att['kind'],
                            'error': (err.message if err else '')[:300], 'attempt': used})
            return {'success': False, 'error': (err.message if err else 'provider error')[:300],
                    'status_code': att['status_code'], 'kind': att['kind'], 'trigger': None,
                    'attempts': attempts, 'hops_used': used, 'correlation_id': cid, 'chain_len': len(chain)}
        _obs_inc('router.failover.exhausted')  # R-183: counter для builtin-алерта core/alerts (failover-chain-exhausted)
        _obs_emit('router.failover.exhausted', 'цепочка исчерпана (max_hops=%d)' % max_hops, level='error',
                  correlation_id=cid, attempts=len(attempts))
        journal_append({'kind': 'exhausted', 'correlation_id': cid, 'max_hops': max_hops, 'attempts': len(attempts)})
        return {'success': False, 'error': 'failover chain exhausted (max_hops=%d)' % max_hops,
                'exhausted': True, 'attempts': attempts, 'hops_used': used, 'correlation_id': cid,
                'chain_len': len(chain)}

    # --- explain (R-053 приёмка) -----------------------------------------

    def explain(self, task=None, correlation_id=''):
        """router explain: куда уйдёт запрос и ПОЧЕМУ (цепочка, breaker, quota, политика триггеров)."""
        task = task if isinstance(task, dict) else {}
        cid = correlation_id or ''
        cfg = self._effective_config(self._cfg)
        self._cfg = cfg
        consent = get_consent()
        allow_cloud = self._allow_cloud(task)
        chain, excluded, primary = self.build_chain(task, allow_cloud=allow_cloud)
        active_local = sorted(set(cfg.get('local_switch_triggers') or []) & set(triggers.LOCAL_SWITCH_TRIGGERS))
        breakers = self.breaker.snapshot()
        hops_view = []
        for i, hop in enumerate(chain):
            key = CircuitBreaker.key(hop)
            hops_view.append({
                'order': i + 1,
                'provider': hop['provider'], 'model': hop['model'], 'tier': hop['tier'],
                'reason': hop.get('reason', ''),
                'breaker': breakers.get(key, {'state': 'closed', 'trips': 0}),
                'quota': _quota_remaining(hop['provider']),
            })
        return {
            'correlation_id': cid,
            'allow_cloud': allow_cloud,
            'task': redact_obj(task),
            'policy': {
                'switch_trigger': 'quota_429_only',
                'switch_triggers': sorted(triggers.SWITCH_TRIGGERS),
                'local_switch_triggers': active_local,
                'all_switch_triggers': sorted(triggers.ALL_SWITCH_TRIGGERS),
                'allow_cloud': allow_cloud,
                'privacy_mode': _privacy_active(),
                'chain_order': [str(x) for x in (cfg.get('chain_order') or [])],
                'health_check': bool(cfg.get('health_check')),
                'adr': 'ADR-12 §12.1 вариант A (решение валидации 28.11.2026): переключение ТОЛЬКО по cloud quota 429; эвристики (timeout/5xx/context_overflow/abort) — нет; YAML-fallback-списка — нет',
                'cooldown_sec': cfg['cooldown_sec'],
                'max_hops': cfg['max_hops'],
                'paid_opt_in': consent['enabled'],
                'cloud_free_enabled': cfg['cloud_free_enabled'],
            },
            'matrix_primary': primary,
            'first_hop': ({'provider': chain[0]['provider'], 'model': chain[0]['model'], 'tier': chain[0]['tier']} if chain else None),
            'chain': hops_view,
            'excluded': excluded,
            'breakers': breakers,
        }

    def status(self, correlation_id=''):
        cfg = self._effective_config(self._cfg)
        self._cfg = cfg
        consent = get_consent()
        chain, excluded, primary = self.build_chain({})
        return {
            'correlation_id': correlation_id,
            'privacy_mode': _privacy_active(),
            'config': redact_obj(cfg),
            'consent': consent,
            'chain': [{'provider': h['provider'], 'model': h['model'], 'tier': h['tier'], 'reason': h.get('reason', ''),
                       'breaker': self.breaker.state(h)} for h in chain],
            'excluded_paid': [{'provider': h['provider'], 'model': h['model'], 'reason': h.get('reason', '')} for h in excluded],
            'breakers': self.breaker.snapshot(),
            'quota': {h['provider']: _quota_remaining(h['provider']) for h in chain},
            'policy': {'switch_trigger': 'quota_429_only', 'switch_triggers': sorted(triggers.SWITCH_TRIGGERS),
                       'local_switch_triggers': sorted(set(cfg.get('local_switch_triggers') or []) & set(triggers.LOCAL_SWITCH_TRIGGERS)),
                       'all_switch_triggers': sorted(triggers.ALL_SWITCH_TRIGGERS),
                       'allow_cloud': self._allow_cloud({}),
                       'privacy_mode': _privacy_active(),
                       'chain_order': [str(x) for x in (cfg.get('chain_order') or [])],
                       'health_check': bool(cfg.get('health_check')),
                       'cooldown_sec': cfg['cooldown_sec'], 'max_hops': cfg['max_hops']},
        }


_ROUTER = None


def get_router():
    global _ROUTER
    with _lock:
        if _ROUTER is None:
            _ROUTER = FailoverRouter()
        return _ROUTER


def set_router(router):
    """Tests: подмена singleton."""
    global _ROUTER
    with _lock:
        _ROUTER = router
        return _ROUTER


def reset_router():
    return set_router(FailoverRouter())
