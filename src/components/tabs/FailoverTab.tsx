import { useCallback, useEffect, useState } from 'react';
import type {
  FailoverExplainResponse,
  FailoverJournalEntry,
  FailoverMetricsResponse,
  FailoverRunResponse,
  FailoverStatusResponse,
  FailoverTier,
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

const TIER_STYLE: Record<FailoverTier, string> = {
  local: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
  cloud_free: 'border-cyan-500/40 bg-cyan-500/10 text-cyan-300',
  cloud_paid: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
};

const TIER_LABEL: Record<FailoverTier, string> = {
  local: 'local',
  cloud_free: 'cloud free',
  cloud_paid: 'cloud paid (opt-in)',
};

const SCRIPT_PRESETS: Record<string, unknown[]> = {
  'все hop ок': [{ status: 200, text: 'ok' }],
  'local 429 → cloud free': [
    { status: 429, message: 'rate limit exceeded', headers: { 'Retry-After': '30' } },
    { status: 200, text: 'ответ cloud free' },
  ],
  'timeout — переключения НЕТ': [{ kind: 'timeout', message: 'read timeout' }, { status: 200, text: 'не должно дойти' }],
  '500 — переключения НЕТ': [{ status: 500, message: 'internal error' }, { status: 200, text: 'не должно дойти' }],
  'все hop 429 → исчерпание (max_hops)': [{ status: 429, message: 'quota' }],
};

export default function FailoverTab() {
  const [status, setStatus] = useState<FailoverStatusResponse | null>(null);
  const [explain, setExplain] = useState<FailoverExplainResponse | null>(null);
  const [metrics, setMetrics] = useState<FailoverMetricsResponse | null>(null);
  const [journal, setJournal] = useState<FailoverJournalEntry[]>([]);
  const [prompt, setPrompt] = useState('');
  const [preset, setPreset] = useState('local 429 → cloud free');
  const [run, setRun] = useState<FailoverRunResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const [s, e, m, j] = await Promise.all([
      getJson<FailoverStatusResponse>('/api/failover/status'),
      getJson<FailoverExplainResponse>('/api/failover/explain?task=' + encodeURIComponent(JSON.stringify({ kind: 'chat' }))),
      getJson<FailoverMetricsResponse>('/api/failover/metrics?limit=50'),
      getJson<{ success: boolean; journal: FailoverJournalEntry[] }>('/api/failover/journal?limit=40'),
    ]);
    if (s) setStatus(s);
    if (e) setExplain(e);
    if (m) setMetrics(m);
    if (j && j.success) setJournal(j.journal);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  const simulate = async () => {
    setBusy(true);
    setNotice(null);
    const r = await postJson<FailoverRunResponse>('/api/failover/simulate', {
      task: { kind: 'chat', q: prompt.trim() || 'demo' },
      script: SCRIPT_PRESETS[preset] || [],
    });
    setBusy(false);
    setRun(r);
    if (!r) setNotice('Сервер недоступен');
    else if (r.success) setNotice(`OK на hop ${r.hop ? `${r.hop.provider}:${r.hop.model}` : '?'} за ${r.hops_used} попыток`);
    else setNotice(r.error || 'Цепочка исчерпана');
    void refresh();
  };

  const toggleConsent = async (enabled: boolean) => {
    const r = await postJson<{ success: boolean; consent?: { enabled: boolean } }>('/api/failover/paid-consent', {
      enabled,
      note: enabled ? 'Включено из UI (явный opt-in, R-052)' : 'Выключено из UI',
    });
    setNotice(r && r.success ? `Cloud paid: ${enabled ? 'ВКЛ (opt-in)' : 'ВЫКЛ'}` : 'Не удалось сменить согласие');
    void refresh();
  };

  const resetBreakers = async () => {
    const r = await postJson<{ success: boolean }>('/api/failover/reset-breakers', {});
    setNotice(r && r.success ? 'Circuit breaker сброшен' : 'Не удалось сбросить breaker');
    void refresh();
  };

  const counters = metrics?.counters || {};
  const gauges = metrics?.gauges || {};
  const chain = explain?.chain || status?.chain || [];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-2xl font-bold">🔀 Роутер / Failover (R-052/R-053)</h2>
        <div className="flex items-center gap-2 flex-wrap text-[11px]">
          <span className="px-2 py-0.5 rounded-md border border-amber-500/40 bg-amber-500/10 text-amber-300 font-semibold">
            триггер переключения — ТОЛЬКО quota 429 (ADR-12 §12.1)
          </span>
          <span className="px-2 py-0.5 rounded-md border border-gray-700 bg-gray-800 text-gray-300">
            cooldown {status?.policy.cooldown_sec ?? 60} с · max_hops {status?.policy.max_hops ?? 3}
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Цепочка (куда уйдёт запрос)</h3>
          <ol className="space-y-1.5 text-xs">
            {chain.map((h: any, idx: any) => {
              const order = 'order' in h ? h.order : idx + 1;
              const breakerState = typeof h.breaker === 'object' && h.breaker !== null ? h.breaker.state : h.breaker;
              return (
                <li key={h.provider + ':' + h.model} className="rounded-lg border border-gray-800 bg-gray-950 px-2 py-1.5">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-gray-500 font-mono w-5">{order}</span>
                    <span className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${TIER_STYLE[h.tier as FailoverTier]}`}>{TIER_LABEL[h.tier as FailoverTier]}</span>
                    <span className="font-mono text-gray-200">{h.provider}:{h.model || '(default)'}</span>
                    {breakerState === 'open' && (
                      <span className="px-1.5 py-0.5 rounded border border-red-500/40 bg-red-500/10 text-red-300 text-[10px] font-semibold">breaker open</span>
                    )}
                  </div>
                  {h.reason && <div className="text-[10px] text-gray-500 mt-1">{h.reason}</div>}
                </li>
              );
            })}
            {chain.length === 0 && <li className="text-gray-500">цепочка пуста</li>}
          </ol>
          {status && status.excluded_paid.length > 0 && (
            <div className="text-[10px] text-gray-500 pt-1 border-t border-gray-800">
              без opt-in исключены paid: {status.excluded_paid.map((h) => `${h.provider}:${h.model}`).join(', ')}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Cloud paid — opt-in</h3>
          <div className="text-xs text-gray-400 space-y-2">
            <div>
              Consent: {status?.consent.enabled ? (
                <span className="text-amber-300 font-semibold">ВКЛ (явный opt-in)</span>
              ) : (
                <span className="text-emerald-300 font-semibold">ВЫКЛ (по умолчанию, нет silent fallback)</span>
              )}
              {status?.consent.note ? <span className="block text-gray-500 mt-1">«{status.consent.note}»</span> : null}
            </div>
            <div className="flex gap-2 flex-wrap">
              <button type="button" disabled={status?.consent.enabled} onClick={() => void toggleConsent(true)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-amber-500/50 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 disabled:opacity-40">
                Разрешить cloud paid
              </button>
              <button type="button" disabled={!status?.consent.enabled} onClick={() => void toggleConsent(false)}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-gray-700 text-gray-300 hover:border-gray-500 disabled:opacity-40">
                Выключить
              </button>
              <button type="button" onClick={() => void resetBreakers()}
                className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-gray-700 text-gray-300 hover:border-gray-500">
                Сбросить breaker'ы
              </button>
            </div>
          </div>
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Метрики router.* (OBS-01)</h3>
          <div className="text-xs text-gray-400 space-y-1 font-mono">
            <div>runs: {counters['router.runs'] ?? 0} · hops: {Object.entries(counters as Record<string, any>).filter(([k]) => k.startsWith('router.hops:')).reduce((a, [, v]) => a + v, 0)}</div>
            <div>switches (429): {Object.entries(counters as Record<string, any>).filter(([k]) => k.startsWith('router.switches')).reduce((a, [, v]) => a + v, 0)} · breaker trips: {counters['router.breaker.trips:provider=ollama'] ?? Object.entries(counters as Record<string, any>).filter(([k]) => k.startsWith('router.breaker.trips')).reduce((a, [, v]) => a + v, 0)}</div>
            <div>no_switch (не-429): {Object.entries(counters as Record<string, any>).filter(([k]) => k.startsWith('router.non_trigger_failures')).reduce((a, [, v]) => a + v, 0)} · skipped: {Object.entries(counters as Record<string, any>).filter(([k]) => k.startsWith('router.breaker.skipped')).reduce((a, [, v]) => a + v, 0)}</div>
            <div>chain len: {gauges['router.chain.len'] ?? '—'} · last latency: {gauges['router.last_latency_ms'] ?? '—'} мс</div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Симуляция failover (fake-провайдер, без сети)</h3>
        <textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          rows={2}
          placeholder="prompt для демо (не уходит в сеть в режиме simulate)…"
          className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm text-gray-100 focus:border-cyan-500 outline-none"
        />
        <div className="flex gap-2 flex-wrap items-center">
          {Object.keys(SCRIPT_PRESETS).map((k: any) => (
            <button key={k} type="button" onClick={() => setPreset(k)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${preset === k ? 'border-cyan-400/70 bg-cyan-500/15 text-cyan-300' : 'border-gray-700 text-gray-300 hover:border-gray-500'}`}>
              {k}
            </button>
          ))}
          <button type="button" disabled={busy} onClick={() => void simulate()}
            className="px-4 py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-cyan-500 to-blue-500 text-white hover:from-cyan-600 hover:to-blue-600 disabled:opacity-50">
            {busy ? '…' : '▶ Симулировать цепочку'}
          </button>
        </div>
        {notice && <div className="text-xs text-amber-300">{notice}</div>}
        {run && (
          <div className="rounded-lg border border-gray-800 bg-gray-950 p-3 text-xs space-y-1.5">
            <div className="text-gray-500">
              success: <span className={run.success ? 'text-emerald-300' : 'text-red-300'}>{String(run.success)}</span>
              {run.hops_used != null && <> · hops_used: <span className="text-gray-300">{run.hops_used}</span></>}
              {run.result ? <> · ответ: <span className="text-gray-200">{String(run.result).slice(0, 120)}</span></> : null}
              {run.error ? <> · ошибка: <span className="text-red-300">{run.error}</span></> : null}
            </div>
            {(run.attempts || []).map((a: any, i: number) => (
              <div key={i} className="rounded-md border border-gray-800 px-2 py-1 flex items-center gap-2 flex-wrap">
                <span className="text-gray-500 font-mono">#{i + 1}</span>
                <span className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${TIER_STYLE[a.hop.tier as FailoverTier]}`}>{TIER_LABEL[a.hop.tier as FailoverTier]}</span>
                <span className="font-mono text-gray-300">{a.hop.provider}:{a.hop.model || '(default)'}</span>
                {a.skipped ? (
                  <span className="text-amber-300">пропущен ({a.skipped})</span>
                ) : a.ok ? (
                  <span className="text-emerald-300">OK · {a.latency_ms} мс</span>
                ) : (
                  <>
                    <span className="text-red-300">status {a.status_code ?? '—'} · {a.kind}</span>
                    <span className={a.trigger === 'quota_429' ? 'text-amber-300 font-semibold' : 'text-gray-500'}>
                      {a.trigger === 'quota_429' ? '→ SWITCH (429)' : '→ no switch (не 429)'}
                    </span>
                  </>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Журнал переключений (data/router/journal.jsonl)</h3>
        <div className="space-y-1 max-h-64 overflow-y-auto text-xs">
          {journal.length === 0 && <div className="text-gray-500">Пока пусто</div>}
          {journal.slice().reverse().map((j: any, i: number) => (
            <div key={i} className="rounded-md bg-gray-950 border border-gray-800 px-2 py-1 flex items-center gap-2 flex-wrap">
              <span className="text-gray-500 font-mono text-[10px]">{j.ts}</span>
              <span className={`font-semibold ${j.kind === 'switch' ? 'text-amber-300' : j.kind === 'no_switch' ? 'text-red-300' : j.kind === 'hop_ok' ? 'text-emerald-300' : 'text-gray-300'}`}>{j.kind}</span>
              {j.from && <span className="font-mono text-gray-400">{j.from}{j.to ? ` → ${j.to}` : ''}</span>}
              {j.hop && !j.from && <span className="font-mono text-gray-400">{j.hop}</span>}
              {j.trigger && <span className="text-amber-300/80">{j.trigger}</span>}
              {j.status_code != null && j.kind === 'no_switch' && <span className="text-red-300/80">status {j.status_code} ({j.error_kind})</span>}
              {j.correlation_id && <span className="text-gray-600 font-mono text-[10px]">{j.correlation_id}</span>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
