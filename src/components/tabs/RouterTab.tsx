import { useCallback, useEffect, useState } from 'react';
import type {
  RouterDecision,
  RouterLookupResponse,
  RouterMatrixResponse,
  RouterQuotaRemaining,
  RouterQuotaResponse,
  RouterResultResponse,
  RouterSimulateResponse,
  RouterStatusResponse,
  RouterSyncResponse,
  RouterTask,
  RouterTaskKind,
  RouterTasksResponse,
  RouterTraceEntry,
  RouterRouteResponse,
  LocalHealthResponse,
  RouterPolicy,
  RouterPolicyResponse,
  RouterProfilesResponse,
  RouterProfileSelectResponse,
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

const TASK_KINDS: RouterTaskKind[] = ['chat', 'code', 'reasoning', 'vision', 'tools', 'summarize', 'long_context', 'stt', 'tts', 'screen'];

function fmtNum(v: number | null | undefined) {
  return v === null || v === undefined ? '—' : String(v);
}

function quotaBar(used: number, limit: number | null) {
  if (limit === null || limit <= 0) return null;
  const pct = Math.max(0, Math.min(100, Math.round((used / limit) * 100)));
  const color = pct >= 90 ? 'bg-red-500/70' : pct >= 70 ? 'bg-amber-500/70' : 'bg-emerald-500/70';
  return (
    <div className="w-28 h-1.5 rounded bg-gray-800 overflow-hidden" title={`${used} / ${limit}`}>
      <div className={`h-full ${color}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

export default function RouterTab() {
  const [status, setStatus] = useState<RouterStatusResponse | null>(null);
  const [routeDef, setRouteDef] = useState<RouterRouteResponse | null>(null);
  const [localHealth, setLocalHealth] = useState<LocalHealthResponse | null>(null);
  const [policy, setPolicy] = useState<RouterPolicy | null>(null);
  const [profiles, setProfiles] = useState<RouterProfilesResponse | null>(null);
  const [matrix, setMatrix] = useState<RouterMatrixResponse | null>(null);
  const [quota, setQuota] = useState<RouterQuotaResponse | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [taskKind, setTaskKind] = useState<RouterTaskKind>('code');
  const [contextTokens, setContextTokens] = useState('8192');
  const [requiresVision, setRequiresVision] = useState(false);
  const [requiresTools, setRequiresTools] = useState(false);
  const [decision, setDecision] = useState<RouterDecision | null>(null);
  const [trace, setTrace] = useState<RouterTraceEntry[] | null>(null);
  const [tasks, setTasks] = useState<RouterTasksResponse | null>(null);
  const [syncUrl, setSyncUrl] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const rd = await getJson<RouterRouteResponse>('/api/router/route/default?kind=chat');
    const lh = await getJson<LocalHealthResponse>('/api/local/health?timeout=1.0');
    if (lh && lh.success) setLocalHealth(lh);
    const pl = await getJson<RouterPolicyResponse>('/api/router/policy');
    if (pl && pl.success) setPolicy(pl.policy);
    const pf = await getJson<RouterProfilesResponse>('/api/router/profiles');
    if (pf && pf.success) setProfiles(pf);
    if (rd && rd.success) setRouteDef(rd);
    const [s, m, q, t] = await Promise.all([
      getJson<RouterStatusResponse>('/api/router/status'),
      getJson<RouterMatrixResponse>('/api/router/matrix'),
      getJson<RouterQuotaResponse>('/api/router/quota'),
      getJson<RouterTasksResponse>('/api/router/tasks'),
    ]);
    if (s) setStatus(s);
    if (m) setMatrix(m);
    if (q) setQuota(q);
    if (t) setTasks(t);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  const runLookup = async () => {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    const task: RouterTask = {
      kind: taskKind,
      context_tokens: parseInt(contextTokens, 10) || 0,
      requires_vision: requiresVision,
      requires_tools: requiresTools,
    };
    const r = await postJson<RouterLookupResponse>('/api/router/lookup', { task });
    setBusy(false);
    if (!r || !r.success) {
      setNotice(r?.error || 'Сервер недоступен');
      return;
    }
    setDecision(r.decision);
    setTrace(null);
    setNotice(null);
    void refresh();
  };

  const runSimulate = async () => {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    const task: RouterTask = {
      kind: taskKind,
      context_tokens: parseInt(contextTokens, 10) || 0,
      requires_vision: requiresVision,
      requires_tools: requiresTools,
    };
    const r = await postJson<RouterSimulateResponse>('/api/router/simulate', { task });
    setBusy(false);
    if (!r || !r.success) {
      setNotice(r?.error || 'Сервер недоступен');
      return;
    }
    setDecision(r.decision);
    setTrace(r.trace);
    setNotice(`Simulate (read-only): ${r.latency_ms} мс, trace ${r.trace.length} записей — state не менялся`);
  };

  const recordResult = async (okVal: boolean) => {
    if (!decision || !decision.provider || busy) return;
    setBusy(true);
    const task: RouterTask = { kind: taskKind, context_tokens: parseInt(contextTokens, 10) || 0, requires_vision: requiresVision, requires_tools: requiresTools };
    const r = await postJson<RouterResultResponse>('/api/router/result', {
      task,
      provider: decision.provider,
      model: decision.model,
      ok: okVal,
      latency_ms: decision.latency_ms,
      tokens: 0,
    });
    setBusy(false);
    setNotice(r?.success ? `Записано: ${decision.provider}/${decision.model} ok=${okVal}` : r?.error || 'Ошибка записи');
    void refresh();
  };

  const selectProfile = async (id: string) => {
    if (busy || !id) return;
    setBusy(true);
    setNotice(null);
    let r = await postJson<RouterProfileSelectResponse>('/api/router/profile/select', { profile: id });
    if (r && r.code === 'confirmation_required' && r.confirmation_id) {
      r = await postJson<RouterProfileSelectResponse>('/api/router/profile/select', { profile: id, confirmation_token: r.confirmation_id });
    }
    setBusy(false);
    if (r?.success) {
      const p = profiles?.profiles.find(x => x.id === r.active);
      setNotice(`Профиль роутера: ${r.active}${p ? ` — ${p.description}` : ''} (chain: ${(p?.chain ?? []).join(' → ')})`);
    } else {
      setNotice(r?.error || 'Ошибка select профиля');
    }
    void refresh();
  };

  const runSync = async () => {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    const r = await postJson<RouterSyncResponse>('/api/router/sync', syncUrl.trim() ? { url: syncUrl.trim() } : {});
    setBusy(false);
    if (r?.success) {
      setNotice(`Sync: добавлено ${r.count}, всего моделей ${r.models}${r.probe && !r.probe.ok ? ` (probe: ${r.probe.error})` : ''}`);
    } else {
      setNotice(r?.error || 'Ошибка sync');
    }
    void refresh();
  };

  const models = matrix?.models ?? [];
  const quotaRows: RouterQuotaRemaining[] = quota?.providers ?? status?.quota ?? [];
  const stats = matrix?.stats ?? status?.matrix;

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h2 className="text-lg font-bold text-white">🧭 Роутер моделей</h2>
          <p className="text-xs text-gray-400">
            R-050 capability matrix + R-051 cloud quota · local-first (ADR-12) · lookup ≤ 5 мс · переключение на cloud ТОЛЬКО по quota 429 (R-053, отдельная lane)
          </p>
        </div>
        <div className="flex items-center gap-2">
          {localHealth && (
            <span
              className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
                localHealth.ok ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-amber-500/10 border-amber-500/40 text-amber-300'
              }`}
              title={localHealth.engines.map((e) => `${e.provider}: ${e.ok ? 'ok' : 'off'} (${e.models.length})`).join('; ')}
            >
              local: {localHealth.summary.online}/{localHealth.summary.total} · models {localHealth.summary.models}
            </span>
          )}
          {policy && policy.no_cloud === true && (
            <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-emerald-500/10 border-emerald-500/40 text-emerald-300" title="Политика роутинга: no_cloud=ON">
              policy no-cloud ON
            </span>
          )}
          {profiles && (
            <label className="flex items-center gap-1.5 text-[11px] text-gray-400" title="R-172 ROUTER-PROFILES: пресет политики роутера (запись в policy.json, hot-reload по mtime)">
              профиль
              <select
                value={profiles.active ?? ''}
                onChange={e => void selectProfile(e.target.value)}
                disabled={busy}
                className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1 text-[11px] text-gray-100 disabled:opacity-50"
              >
                <option value="" disabled>— ручная policy —</option>
                {profiles.profiles.map(p => (
                  <option key={p.id} value={p.id}>{p.id}{p.no_cloud ? ' · no-cloud' : ''}</option>
                ))}
              </select>
              {profiles.active && (
                <span className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${profiles.active === 'private' ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-cyan-500/10 border-cyan-500/40 text-cyan-300'}`}>
                  active: {profiles.active}
                </span>
              )}
            </label>
          )}
          {routeDef && (
            <span
              className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
                routeDef.allow_cloud_effective
                  ? 'bg-amber-500/10 border-amber-500/40 text-amber-300'
                  : 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
              }`}
              title={`Единый роутер (envelope ${routeDef.envelope}): no-cloud ${routeDef.allow_cloud_effective ? 'OFF (cloud opt-in)' : 'ON (local-first)'}`}
            >
              no-cloud: {routeDef.allow_cloud_effective ? 'OFF' : 'ON'} · {routeDef.decision.provider}/{routeDef.decision.model}
            </span>
          )}
          <input
            value={syncUrl}
            onChange={e => setSyncUrl(e.target.value)}
            placeholder="http://localhost:11434 (probe /api/tags)"
            className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-200 w-56"
          />
          <button
            type="button"
            onClick={runSync}
            disabled={busy}
            className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-700 hover:bg-gray-600 text-gray-200 disabled:opacity-50"
          >
            Sync
          </button>
        </div>
      </div>

      {notice && (
        <div className="px-3 py-2 rounded-lg text-xs border bg-cyan-500/10 border-cyan-500/40 text-cyan-200">{notice}</div>
      )}

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="text-[11px] text-gray-500 uppercase">Моделей в матрице</div>
          <div className="text-xl font-bold text-white font-mono">{stats?.models ?? '—'}</div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="text-[11px] text-gray-500 uppercase">local_model_utilization_rate</div>
          <div className="text-xl font-bold text-emerald-300 font-mono">
            {stats?.local_model_utilization_rate === null || stats?.local_model_utilization_rate === undefined
              ? '—'
              : `${Math.round(stats.local_model_utilization_rate * 100)}%`}
          </div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="text-[11px] text-gray-500 uppercase">lookup последнего</div>
          <div className="text-xl font-bold text-cyan-300 font-mono">
            {status?.metrics?.gauges?.['router.lookup_ms.last'] !== undefined ? `${status.metrics.gauges['router.lookup_ms.last']} мс` : '—'}
          </div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="text-[11px] text-gray-500 uppercase">VRAM free</div>
          <div className="text-xl font-bold text-amber-300 font-mono">
            {stats?.vram_free_gb === null || stats?.vram_free_gb === undefined ? '—' : `${stats.vram_free_gb} GB`}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-gray-200">Lookup задачи → модель (R-050)</h3>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-gray-400">
            kind
            <select
              value={taskKind}
              onChange={e => setTaskKind(e.target.value as RouterTaskKind)}
              className="block mt-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
            >
              {TASK_KINDS.map(k => (
                <option key={k} value={k}>{k}</option>
              ))}
            </select>
          </label>
          <label className="text-xs text-gray-400">
            context_tokens
            <input
              value={contextTokens}
              onChange={e => setContextTokens(e.target.value)}
              className="block mt-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100 w-24 font-mono"
            />
          </label>
          <label className="text-xs text-gray-400 flex items-center gap-1.5 pb-1.5">
            <input type="checkbox" checked={requiresVision} onChange={e => setRequiresVision(e.target.checked)} />
            vision
          </label>
          <label className="text-xs text-gray-400 flex items-center gap-1.5 pb-1.5">
            <input type="checkbox" checked={requiresTools} onChange={e => setRequiresTools(e.target.checked)} />
            tools
          </label>
          <button
            type="button"
            onClick={runLookup}
            disabled={busy}
            className="px-4 py-1.5 rounded-lg text-xs font-bold bg-gradient-to-r from-emerald-500 to-cyan-500 hover:from-emerald-600 hover:to-cyan-600 text-white disabled:opacity-50"
          >
            Lookup
          </button>
          <button
            type="button"
            onClick={runSimulate}
            disabled={busy}
            title="R-093: read-only симуляция — decision + reason trace, state не меняется"
            className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-700 hover:bg-gray-600 text-gray-200 disabled:opacity-50"
          >
            Simulate (trace)
          </button>
        </div>
        {decision && (
          <div className="rounded-lg border border-gray-700 bg-gray-950/60 p-3 space-y-1.5">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <div className="text-sm font-mono text-cyan-300">
                {decision.provider ? `${decision.provider}/${decision.model}` : '— нет кандидата —'}
                <span className="text-gray-500 text-xs ml-2">{decision.latency_ms} мс · candidates: {decision.candidates ?? 0}</span>
              </div>
              {decision.provider && (
                <div className="flex gap-2">
                  <button type="button" onClick={() => recordResult(true)} disabled={busy}
                    className="px-3 py-1 rounded-lg text-xs font-bold bg-emerald-600/80 hover:bg-emerald-500 text-white disabled:opacity-50">✓ ok</button>
                  <button type="button" onClick={() => recordResult(false)} disabled={busy}
                    className="px-3 py-1 rounded-lg text-xs font-bold bg-red-600/80 hover:bg-red-500 text-white disabled:opacity-50">✗ fail</button>
                </div>
              )}
            </div>
            <div className="text-[11px] text-gray-400 break-words">{decision.reason}</div>
          </div>
        )}
        {trace && trace.length > 0 && (
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3">
            <div className="text-[11px] font-bold text-gray-400 mb-1.5">
              reason trace (R-093, simulate) — score / skipped:
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-[11px]">
                <thead>
                  <tr className="text-left text-gray-600 border-b border-gray-800">
                    <th className="py-1 pr-2">Кандидат</th>
                    <th className="py-1 pr-2">Тип</th>
                    <th className="py-1 pr-2">Score</th>
                    <th className="py-1 pr-2">Статус</th>
                  </tr>
                </thead>
                <tbody>
                  {trace.map((t, i) => (
                    <tr key={i} className={`border-b border-gray-800/60 ${t.selected ? 'bg-emerald-500/10' : ''}`}>
                      <td className="py-1 pr-2 font-mono text-gray-300">{t.key ?? t.provider}</td>
                      <td className="py-1 pr-2 text-gray-500">{t.kind ?? '—'}</td>
                      <td className="py-1 pr-2 font-mono text-gray-400">{t.score !== undefined ? t.score : '—'}</td>
                      <td className="py-1 pr-2">
                        {t.selected ? (
                          <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold border bg-emerald-500/10 border-emerald-500/40 text-emerald-300">selected</span>
                        ) : t.skipped ? (
                          <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold border bg-red-500/10 border-red-500/40 text-red-300">skip: {t.why}</span>
                        ) : (
                          <span className="text-gray-600">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4">
        <h3 className="text-sm font-bold text-gray-200 mb-2">
          R-093 ROUTE-02 — роутинг по типу задачи (task → model, read-only overview)
        </h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">Задача</th>
                <th className="py-1.5 pr-3">Требует</th>
                <th className="py-1.5 pr-3">Модель</th>
                <th className="py-1.5 pr-3">Почему (reason)</th>
              </tr>
            </thead>
            <tbody>
              {(tasks?.overview ?? []).map(o => (
                <tr key={o.kind} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                  <td className="py-1.5 pr-3 font-mono text-gray-200" title={o.label}>{o.kind}</td>
                  <td className="py-1.5 pr-3 text-gray-400">{o.required_capabilities.join(', ')}</td>
                  <td className="py-1.5 pr-3 font-mono text-cyan-300">
                    {o.decision.provider ? `${o.decision.provider}/${o.decision.model}` : '— нет кандидата —'}
                  </td>
                  <td className="py-1.5 pr-3 text-[11px] text-gray-500 max-w-md break-words">{o.decision.reason}</td>
                </tr>
              ))}
              {(tasks?.overview ?? []).length === 0 && (
                <tr><td colSpan={4} className="py-3 text-center text-gray-500">Нет данных /api/router/tasks</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4">
        <h3 className="text-sm font-bold text-gray-200 mb-2">Матрица моделей (tasks × models × VRAM × success-rate)</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">Модель</th>
                <th className="py-1.5 pr-3">Тип</th>
                <th className="py-1.5 pr-3">Capabilities</th>
                <th className="py-1.5 pr-3">Purposes (registry)</th>
                <th className="py-1.5 pr-3">VRAM GB</th>
                <th className="py-1.5 pr-3">Ctx</th>
                <th className="py-1.5 pr-3">Success</th>
                <th className="py-1.5 pr-3">Avg ms</th>
              </tr>
            </thead>
            <tbody>
              {models.map(m => (
                <tr key={`${m.provider}/${m.model}`} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                  <td className="py-1.5 pr-3 font-mono text-gray-200">{m.provider}/{m.model || '(default)'}</td>
                  <td className="py-1.5 pr-3">
                    <span className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${m.kind === 'local' ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-blue-500/10 border-blue-500/40 text-blue-300'}`}>
                      {m.kind}{m.free ? ' ·free' : ''}
                    </span>
                  </td>
                  <td className="py-1.5 pr-3 text-gray-400">{m.capabilities.join(', ')}</td>
                  <td className="py-1.5 pr-3 text-gray-500">{(m.purposes ?? []).join(', ') || '—'}</td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">{fmtNum(m.vram_gb)}</td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">{fmtNum(m.context_tokens)}</td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">
                    {m.success_rate === null ? '—' : `${Math.round(m.success_rate * 100)}% (${m.successes}/${m.attempts})`}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">{fmtNum(m.avg_latency_ms)}</td>
                </tr>
              ))}
              {models.length === 0 && (
                <tr><td colSpan={8} className="py-3 text-center text-gray-500">Матрица пуста — нажмите Sync</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4">
        <h3 className="text-sm font-bold text-gray-200 mb-2">Cloud quota per provider (R-051, hard-stop, без silent paid-fallback)</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">Провайдер</th>
                <th className="py-1.5 pr-3">tokens/hour</th>
                <th className="py-1.5 pr-3">req/day</th>
                <th className="py-1.5 pr-3">cost/day cap</th>
                <th className="py-1.5 pr-3">Статус</th>
              </tr>
            </thead>
            <tbody>
              {quotaRows.map(p => (
                <tr key={p.provider} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                  <td className="py-1.5 pr-3 font-mono text-gray-200">
                    {p.provider}
                    {p.free && <span className="ml-1.5 px-1.5 py-0.5 rounded text-[10px] border bg-gray-800 border-gray-700 text-gray-400">free</span>}
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">
                    <div className="flex items-center gap-2">
                      {quotaBar(p.used_tokens_hour, p.limits.tokens_hour)}
                      <span>{p.tokens_hour === null ? '∞' : `${p.tokens_hour} left`}</span>
                    </div>
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">
                    <div className="flex items-center gap-2">
                      {quotaBar(p.used_req_day, p.limits.req_day)}
                      <span>{p.req_day === null ? '∞' : `${p.req_day} left`}</span>
                    </div>
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-gray-300">{p.daily_cost_cap_usd === null ? '—' : `$${p.used_cost_day_usd.toFixed(4)} / $${p.daily_cost_cap_usd}`}</td>
                  <td className="py-1.5 pr-3">
                    {p.hard_stopped ? (
                      <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-red-500/10 border-red-500/50 text-red-300">HARD-STOP · {p.reason}</span>
                    ) : (
                      <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-emerald-500/10 border-emerald-500/40 text-emerald-300">ok</span>
                    )}
                  </td>
                </tr>
              ))}
              {quotaRows.length === 0 && (
                <tr><td colSpan={5} className="py-3 text-center text-gray-500">Нет данных quota</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
