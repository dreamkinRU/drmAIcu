import { useCallback, useEffect, useState } from 'react';
import type {
  SandboxAllowResponse,
  SandboxCheckResponse,
  SandboxPolicyData,
  SandboxStatusResponse,
  SandboxVerifyResponse,
  SandboxViolation,
} from '../../types';
import { usePoll } from '../../utils/poll';
import { usePrefs } from '../../utils/prefs';

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

async function postJson<T>(url: string, body: unknown): Promise<T | null> {
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

const METHOD_STYLE: Record<string, string> = {
  appcontainer: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
  restricted_token: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
  'namespaces+seccomp': 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
  namespaces: 'border-cyan-500/40 bg-cyan-500/10 text-cyan-300',
  none: 'border-red-500/40 bg-red-500/10 text-red-300',
};

export default function SandboxTab() {
  const [status, setStatus] = useState<SandboxStatusResponse | null>(null);
  const [policy, setPolicy] = useState<SandboxPolicyData | null>(null);
  const [violations, setViolations] = useState<SandboxViolation[]>([]);
  const [metrics, setMetrics] = useState<{ counters: Record<string, number>; events: Array<Record<string, unknown>> } | null>(null);
  const [verifyPath, setVerifyPath] = useState('');
  const [verify, setVerify] = useState<SandboxVerifyResponse | null>(null);
  const [checkKind, setCheckKind] = useState<'network' | 'file'>('network');
  const [checkTarget, setCheckTarget] = useState('');
  const [check, setCheck] = useState<SandboxCheckResponse | null>(null);
  const [allowKind, setAllowKind] = useState<'network' | 'file' | 'trusted_signer'>('network');
  const [allowValue, setAllowValue] = useState('');
  const [allowToken, setAllowToken] = useState('');
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  type WriteAudit = { success: boolean; total: number; ok: number; allowlisted: number; missing: number; rows: Array<{ route: string; file: string; status: string; reason: string }> };
  const [audit, setAudit] = useState<WriteAudit | null>(null);
  const [auditOnlyMissing, setAuditOnlyMissing] = useState(false);

  useEffect(() => {
    let alive = true;
    const tick = () => { void getJson<WriteAudit>('/api/security/write-audit').then((d) => { if (alive && d && d.success) setAudit(d); }); };
    tick();
    const id = setInterval(tick, 30000);
    return () => { alive = false; clearInterval(id); };
  }, []);

  const refresh = useCallback(async () => {
    const [s, p, v, m] = await Promise.all([
      getJson<SandboxStatusResponse>('/api/sandbox/status'),
      getJson<{ success: boolean; policy: SandboxPolicyData }>('/api/sandbox/policy'),
      getJson<{ success: boolean; violations: SandboxViolation[] }>('/api/sandbox/violations?limit=40'),
      getJson<{ success: boolean; counters: Record<string, number>; events: Array<Record<string, unknown>> }>('/api/sandbox/metrics?limit=50'),
    ]);
    if (s) setStatus(s);
    if (p && p.success) setPolicy(p.policy);
    if (v && v.success) setViolations(v.violations);
    if (m && m.success) setMetrics({ counters: m.counters, events: m.events });
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  const runVerify = async () => {
    setBusy(true);
    setNotice(null);
    const r = await postJson<SandboxVerifyResponse>('/api/sandbox/verify', { path: verifyPath.trim() });
    setBusy(false);
    setVerify(r);
    if (!r) setNotice('Сервер недоступен');
    else setNotice(r.verification.ok ? `OK · signer=${r.verification.signer} · sha256=${r.verification.hash.slice(0, 16)}…` : `FAIL CLOSED: ${r.verification.reason}`);
    void refresh();
  };

  const runCheck = async () => {
    setBusy(true);
    setNotice(null);
    const r = await postJson<SandboxCheckResponse>('/api/sandbox/check', { kind: checkKind, target: checkTarget.trim() });
    setBusy(false);
    setCheck(r);
    if (r) setNotice(r.allowed ? 'ALLOWED (в allowlist)' : 'BLOCKED — записано в violations journal (sandbox_violations_blocked)');
    void refresh();
  };

  const runAllow = async (withToken: boolean) => {
    setBusy(true);
    setNotice(null);
    const body: Record<string, unknown> = { kind: allowKind, value: allowValue.trim() };
    if (withToken && allowToken.trim()) body.confirmation_token = allowToken.trim();
    const r = await postJson<SandboxAllowResponse>('/api/sandbox/policy/allow', body);
    setBusy(false);
    if (!r) setNotice('Сервер недоступен');
    else if (r.status === 'confirmation_required' && r.confirmation) {
      setAllowToken(r.confirmation.id);
      setNotice(`CRITICAL: confirmation выдан (TTL ${r.confirmation.expires_in ?? 900}с, single-use). Повторите с токеном.`);
    } else if (r.success && r.status === 'applied') {
      setAllowToken('');
      setNotice('Allowlist обновлён (подтверждено, single-use token)');
      if (r.policy) setPolicy(r.policy);
    } else setNotice(r.error || `Не удалось применить (${r.code || 'error'})`);
    void refresh();
  };

  const runtime = status?.runtime;
  const counters = status?.counters || {};
  const blockedTotal = Object.entries(counters as Record<string, number>)
    .filter(([k]) => k.startsWith('sandbox_violations_blocked'))
    .reduce((a, [, v]) => a + v, 0);
  const workers = policy?.workers || {};

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-2xl font-bold">🛡️ Sandbox (R-060/R-061)</h2>
        <div className="flex items-center gap-2 flex-wrap text-[11px]">
          <span className={`px-2 py-0.5 rounded-md border font-semibold ${METHOD_STYLE[runtime?.sandbox || 'none'] || 'border-gray-700 bg-gray-800 text-gray-300'}`}>
            {runtime ? `${runtime.platform} · ${runtime.sandbox}` : '—'}
          </span>
          <span className={`px-2 py-0.5 rounded-md border font-semibold ${runtime?.available ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300' : 'border-red-500/40 bg-red-500/10 text-red-300'}`}>
            {runtime?.available ? 'available' : 'fail closed'}
          </span>
          <span className="px-2 py-0.5 rounded-md border border-amber-500/40 bg-amber-500/10 text-amber-300 font-semibold">
            sandbox_violations_blocked: {blockedTotal}
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Runtime (check_runtime)</h3>
          <div className="text-xs text-gray-400 space-y-1 font-mono">
            <div>platform: <span className="text-gray-200">{runtime?.platform ?? '—'}</span></div>
            <div>method: <span className="text-gray-200">{runtime?.sandbox ?? '—'}</span></div>
            <div>available: <span className={runtime?.available ? 'text-emerald-300' : 'text-red-300'}>{String(!!runtime?.available)}</span></div>
            {runtime?.detail?.appcontainer !== undefined && <div>AppContainer: <span className="text-gray-200">{String(runtime.detail.appcontainer)}</span></div>}
            {runtime?.detail?.seccomp !== undefined && <div>seccomp: <span className="text-gray-200">{String(runtime.detail.seccomp)}</span> · namespaces: <span className="text-gray-200">{String(runtime.detail.namespaces)}</span></div>}
            {runtime?.checked_at && <div className="text-gray-600">checked_at: {runtime.checked_at}</div>}
          </div>
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Policy allowlist (default-deny)</h3>
          <div className="text-xs text-gray-400 space-y-1.5">
            <div>
              <span className="text-gray-500 uppercase text-[10px]">network</span>
              <div className="flex flex-wrap gap-1 mt-1">
                {(policy?.network || []).length === 0 && <span className="text-gray-600">пусто (deny all)</span>}
                {(policy?.network || []).map((h) => (
                  <span key={h} className="px-1.5 py-0.5 rounded border border-cyan-500/40 bg-cyan-500/10 text-cyan-300 font-mono text-[10px]">{h}</span>
                ))}
              </div>
            </div>
            <div>
              <span className="text-gray-500 uppercase text-[10px]">files</span>
              <div className="flex flex-wrap gap-1 mt-1">
                {(policy?.files || []).length === 0 && <span className="text-gray-600">пусто (deny all)</span>}
                {(policy?.files || []).map((f) => (
                  <span key={f} className="px-1.5 py-0.5 rounded border border-cyan-500/40 bg-cyan-500/10 text-cyan-300 font-mono text-[10px] break-all">{f}</span>
                ))}
              </div>
            </div>
            <div className="text-[10px] text-gray-500">
              trusted_signers: {(policy?.trusted_signers || []).join(', ') || '—'} · enforce: {String(!!policy?.enforce)}
            </div>
            <div className="text-[10px] text-gray-500">
              workers sandboxed: {Object.entries(workers).filter(([, w]) => w.enabled).map(([k]) => k).join(', ') || '—'}
            </div>
          </div>
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Метрики sandbox.* (OBS-01)</h3>
          <div className="text-xs text-gray-400 space-y-1 font-mono max-h-40 overflow-y-auto">
            {Object.entries(counters as Record<string, number>).length === 0 && <div className="text-gray-600">нет счётчиков</div>}
            {Object.entries(counters as Record<string, number>).map(([k, v]) => (
              <div key={k} className="flex justify-between gap-2">
                <span className="text-gray-500 break-all">{k}</span>
                <span className="text-gray-200">{v}</span>
              </div>
            ))}
            {metrics && <div className="text-gray-600 pt-1 border-t border-gray-800">sandbox events (OBS-01): {metrics.events.length}</div>}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">verify_package (контракт lane8, fail closed)</h3>
          <input
            value={verifyPath}
            onChange={(e) => setVerifyPath(e.target.value)}
            placeholder="путь к пакету (файл или каталог)…"
            className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm text-gray-100 focus:border-cyan-500 outline-none"
          />
          <button type="button" disabled={busy || !verifyPath.trim()} onClick={() => void runVerify()}
            className="px-4 py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-cyan-500 to-blue-500 text-white hover:from-cyan-600 hover:to-blue-600 disabled:opacity-50">
            ▶ Проверить пакет
          </button>
          {verify && (
            <div className="rounded-lg border border-gray-800 bg-gray-950 p-2 text-[11px] font-mono space-y-1 break-all">
              <div>ok: <span className={verify.verification.ok ? 'text-emerald-300' : 'text-red-300'}>{String(verify.verification.ok)}</span></div>
              <div>reason: <span className="text-gray-300">{verify.verification.reason}</span></div>
              <div>signer: <span className="text-gray-300">{verify.verification.signer || '—'}</span></div>
              <div>sha256: <span className="text-gray-400">{verify.verification.hash || '—'}</span></div>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Проверка allowlist</h3>
          <div className="flex gap-2">
            {(['network', 'file'] as const).map((k) => (
              <button key={k} type="button" onClick={() => setCheckKind(k)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${checkKind === k ? 'border-cyan-400/70 bg-cyan-500/15 text-cyan-300' : 'border-gray-700 text-gray-300 hover:border-gray-500'}`}>
                {k}
              </button>
            ))}
          </div>
          <input
            value={checkTarget}
            onChange={(e) => setCheckTarget(e.target.value)}
            placeholder={checkKind === 'network' ? 'host, напр. api.example.com' : 'путь, напр. /tmp/work'}
            className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm text-gray-100 focus:border-cyan-500 outline-none"
          />
          <button type="button" disabled={busy || !checkTarget.trim()} onClick={() => void runCheck()}
            className="px-4 py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-cyan-500 to-blue-500 text-white hover:from-cyan-600 hover:to-blue-600 disabled:opacity-50">
            ▶ Проверить доступ
          </button>
          {check && (
            <div className="text-[11px]">
              <span className={check.allowed ? 'text-emerald-300 font-semibold' : 'text-red-300 font-semibold'}>
                {check.allowed ? 'ALLOWED' : 'BLOCKED'}
              </span>
              <span className="text-gray-500"> · {check.kind}: {check.target}</span>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
          <h3 className="text-sm font-bold text-amber-300 uppercase tracking-wider">Allowlist += (CRITICAL, confirmation token)</h3>
          <div className="flex gap-2 flex-wrap">
            {(['network', 'file', 'trusted_signer'] as const).map((k) => (
              <button key={k} type="button" onClick={() => setAllowKind(k)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${allowKind === k ? 'border-amber-400/70 bg-amber-500/15 text-amber-300' : 'border-gray-700 text-gray-300 hover:border-gray-500'}`}>
                {k}
              </button>
            ))}
          </div>
          <input
            value={allowValue}
            onChange={(e) => setAllowValue(e.target.value)}
            placeholder="значение (host / путь / signer)…"
            className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm text-gray-100 focus:border-amber-500 outline-none"
          />
          {allowToken && (
            <input
              value={allowToken}
              onChange={(e) => setAllowToken(e.target.value)}
              placeholder="confirmation_token…"
              className="w-full rounded-lg bg-gray-950 border border-amber-500/50 px-3 py-2 text-xs text-amber-200 font-mono focus:border-amber-400 outline-none"
            />
          )}
          <div className="flex gap-2">
            <button type="button" disabled={busy || !allowValue.trim()} onClick={() => void runAllow(false)}
              className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-amber-500/50 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40">
              Запросить token
            </button>
            <button type="button" disabled={busy || !allowValue.trim() || !allowToken.trim()} onClick={() => void runAllow(true)}
              className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gradient-to-r from-amber-500 to-orange-500 text-white hover:from-amber-600 hover:to-orange-600 disabled:opacity-50">
              Применить (token)
            </button>
          </div>
        </div>
      </div>

      {notice && <div className="text-xs text-amber-300">{notice}</div>}

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2" data-testid="write-audit-panel">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">
          Аудит mutating API (token) — wave 14
        </h3>
        {audit && (
          <div className="flex items-center gap-3 text-xs text-gray-400">
            <span>всего {audit.total} · с token {audit.ok} · allowlist {audit.allowlisted} · без token {audit.missing}</span>
            <label className="inline-flex items-center gap-1 cursor-pointer select-none">
              <input
                type="checkbox"
                data-testid="write-audit-only-missing"
                checked={auditOnlyMissing}
                onChange={(e) => setAuditOnlyMissing(e.target.checked)}
              />
              только без token
            </label>
          </div>
        )}
        <div className="space-y-1 max-h-64 overflow-y-auto text-xs">
          {!audit && <div className="text-gray-500">Загрузка…</div>}
          {audit?.rows.filter((r) => r.status !== 'ok' && (!auditOnlyMissing || r.status === 'missing')).map((r, i) => (
            <div key={i} className="rounded-md bg-gray-950 border border-gray-800 px-2 py-1 flex items-center gap-2 flex-wrap">
              <span className={`font-semibold ${r.status === 'missing' ? 'text-red-300' : 'text-amber-300'}`}>{r.status}</span>
              <span className="font-mono text-gray-300 break-all">{r.route || r.file}</span>
              <span className="text-gray-600">{r.file}</span>
              {r.reason && <span className="text-gray-600">{r.reason}</span>}
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Журнал нарушений (data/sandbox/violations.jsonl)</h3>
        <div className="space-y-1 max-h-64 overflow-y-auto text-xs">
          {violations.length === 0 && <div className="text-gray-500">Пока пусто</div>}
          {violations.slice().reverse().map((v, i) => (
            <div key={i} className="rounded-md bg-gray-950 border border-gray-800 px-2 py-1 flex items-center gap-2 flex-wrap">
              <span className="text-gray-500 font-mono text-[10px]">{v.ts}</span>
              <span className="font-semibold text-red-300">{v.kind}</span>
              <span className="font-mono text-gray-400 break-all">{v.target}</span>
              {v.detail && <span className="text-gray-600">{v.detail}</span>}
              {v.correlation_id && <span className="text-gray-600 font-mono text-[10px]">{v.correlation_id}</span>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
