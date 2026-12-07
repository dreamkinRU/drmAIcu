import { useCallback, useEffect, useState } from 'react';
import DomainStatusPanel from '../ui/DomainStatusPanel';
import type {
  ScreenAutoCapabilitiesResponse,
  ScreenAutoExecResponse,
  ScreenAutoGateCheckResponse,
  ScreenAutoJournalEntry,
  ScreenAutoMetricsResponse,
  ScreenAutoStatusResponse,
  ScreenUiaAuditRunResponse,
  ScreenUiaAuditStatusResponse,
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

function chip(ok: boolean, label: string) {
  return (
    <span
      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
        ok ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-gray-800 border-gray-700 text-gray-400'
      }`}
      title={label}
    >
      {ok ? '●' : '○'} {label}
    </span>
  );
}

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`;
}

export default function AutoTab() {
  const [status, setStatus] = useState<ScreenAutoStatusResponse | null>(null);
  const [metrics, setMetrics] = useState<ScreenAutoMetricsResponse | null>(null);
  const [caps, setCaps] = useState<ScreenAutoCapabilitiesResponse | null>(null);
  const [journal, setJournal] = useState<ScreenAutoJournalEntry[]>([]);
  const [action, setAction] = useState('click');
  const [paramsText, setParamsText] = useState('{"x": 100, "y": 100}');
  const [token, setToken] = useState('');
  const [batchText, setBatchText] = useState('[{"action": "click", "params": {"x": 100, "y": 100}}]');
  const [gateStepText, setGateStepText] = useState('{"action": "delete", "target": "Корзина", "critical": true}');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [result, setResult] = useState<ScreenAutoExecResponse | ScreenAutoGateCheckResponse | null>(null);
  // R-085: UIA-аудит (core/screen/uia_audit.py) — матрица «приложение → доступно»
  const [audit, setAudit] = useState<ScreenUiaAuditStatusResponse | null>(null);
  const [auditBusy, setAuditBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [s, m, c, j, ua] = await Promise.all([
      getJson<ScreenAutoStatusResponse>('/api/screen-auto/status'),
      getJson<ScreenAutoMetricsResponse>('/api/screen-auto/metrics?limit=50'),
      getJson<ScreenAutoCapabilitiesResponse>('/api/screen-auto/capabilities'),
      getJson<{ success: boolean; journal: ScreenAutoJournalEntry[] }>('/api/screen-auto/journal?limit=30'),
      getJson<ScreenUiaAuditStatusResponse>('/api/screen-auto/uia/audit'),
    ]);
    if (s) setStatus(s);
    if (m) setMetrics(m);
    if (c) setCaps(c);
    if (j && j.success) setJournal(j.journal);
    if (ua) setAudit(ua);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  const parseJson = (text: string): { ok: boolean; value?: unknown; error?: string } => {
    try {
      return { ok: true, value: JSON.parse(text) };
    } catch (e) {
      return { ok: false, error: String(e) };
    }
  };

  const runAction = async () => {
    if (busy) return;
    const p = parseJson(paramsText);
    if (!p.ok) {
      setNotice(`params JSON: ${p.error}`);
      return;
    }
    setBusy(true);
    setNotice(null);
    setResult(null);
    const r = await postJson<ScreenAutoExecResponse>('/api/screen-auto/action', {
      action,
      params: p.value,
      confirmation_token: token.trim() || undefined,
    });
    setBusy(false);
    setResult(r);
    if (!r) setNotice('Сервер недоступен');
    else if (r.status === 'confirmation_required') {
      const conf = r.confirmation as { id?: string } | undefined;
      setNotice(`Требуется подтверждение (${r.permission || 'WRITE'}) — confirmation id: ${conf?.id || '?'}. Подтвердите и передайте token.`);
      if (conf?.id) setToken(conf.id);
    } else if (r.success) setNotice(`Выполнено: ${r.action || action} (${r.backend || ''}, ${r.elapsed_ms ?? '?'} мс)`);
    else setNotice(r.error || r.code || 'Ошибка');
    void refresh();
  };

  const runBatch = async () => {
    if (busy) return;
    const p = parseJson(batchText);
    if (!p.ok || !Array.isArray(p.value)) {
      setNotice(`steps JSON (array): ${p.error || 'ожидается массив'}`);
      return;
    }
    setBusy(true);
    setNotice(null);
    setResult(null);
    const r = await postJson<ScreenAutoExecResponse>('/api/screen-auto/batch', {
      steps: p.value,
      confirmation_token: token.trim() || undefined,
    });
    setBusy(false);
    setResult(r);
    if (!r) setNotice('Сервер недоступен');
    else if (r.status === 'confirmation_required') {
      const conf = r.confirmation as { id?: string } | undefined;
      setNotice(`Batch требует подтверждения — confirmation id: ${conf?.id || '?'}`);
      if (conf?.id) setToken(conf.id);
    } else if (r.success) setNotice(`Batch: ${r.completed}/${r.total} шагов`);
    else setNotice(r.error || r.code || 'Batch не выполнен (fail-fast)');
    void refresh();
  };

  const runGate = async () => {
    if (busy) return;
    const p = parseJson(gateStepText);
    if (!p.ok || typeof p.value !== 'object' || p.value === null) {
      setNotice(`step JSON: ${p.error || 'ожидается объект'}`);
      return;
    }
    setBusy(true);
    setNotice(null);
    setResult(null);
    const r = await postJson<ScreenAutoGateCheckResponse>('/api/screen-auto/gate/check', { step: p.value });
    setBusy(false);
    setResult(r);
    if (!r || !r.verdict) setNotice('Сервер недоступен');
    else setNotice(r.verdict.allowed ? `Gate: allowed (${r.verdict.reason})` : `Gate: BLOCKED (${r.verdict.reason})`);
    void refresh();
  };

  // R-085: запуск аудита UIA (read-only enumeration, отчёт → data/screen/uia_audit.json)
  const runUiaAudit = async () => {
    setAuditBusy(true);
    setNotice(null);
    try {
      const r = await postJson<ScreenUiaAuditRunResponse>('/api/screen-auto/uia/audit/run', {});
      if (r && r.success && r.report) {
        setNotice(`UIA-аудит: приложений ${r.report.summary.apps_total}, доступно yes=${r.report.summary.accessible_yes} partial=${r.report.summary.accessible_partial} no=${r.report.summary.accessible_no}; vision-fallback: ${r.report.summary.vision_fallback_apps.length}`);
      } else {
        setNotice(r && !r.success ? `аудит не выполнен: ${r.error || r.code}` : 'сервер недоступен');
      }
      await refresh();
    } finally {
      setAuditBusy(false);
    }
  };

  const runAbort = async () => {
    const r = await postJson<{ success: boolean }>('/api/screen-auto/abort', {});
    setNotice(r && r.success ? 'Abort установлен (fail-safe)' : 'Не удалось установить abort');
    void refresh();
  };

  const gauges = metrics?.gauges || {};
  const gateStats = metrics?.gate;
  const successRate = (gauges['screen.computer_use_success_rate'] as number | undefined) ?? gateStats?.success_rate;
  const actionNames = (caps?.capabilities || []).map(c => c.id.replace('screen.', ''));

  return (
    <div className="space-y-6">
      <DomainStatusPanel title="Домен AUTONOMY+SEC (R-126/R-136/R-147) — runs/лимиты/kill-switch, security-политика" url="/api/vibe/autonomy/status" />
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-2xl font-bold">🖱️ OS-автоматизация (SCREEN-03/04)</h2>
        <div className="flex items-center gap-2 flex-wrap">
          {status && Object.entries(status.backends as Record<string, any>).map(([k, v]) => (
            <span key={k}>{chip(v.available, k)}</span>
          ))}
          {status && chip(status.gate.available, 'vlm-gate')}
          {status && chip(!status.autonomous, 'no-autonomous')}
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-1 text-sm">
          <div className="text-xs uppercase tracking-wider text-gray-500 font-bold">Ресурсы / экран</div>
          <div>Экран: {status?.screen ? `${status.screen.width}×${status.screen.height}` : '—'}</div>
          <div>RAM: {status?.resources.ram.supported ? `${status.resources.ram.used_gb}/${status.resources.ram.total_gb} GB` : 'н/д'}</div>
          <div>VRAM: {status?.resources.vram.supported ? `${status.resources.vram.used_gb}/${status.resources.vram.total_gb} GB` : 'н/д'}</div>
          <div>Abort: {status?.abort_set ? '🛑 установлен' : 'нет'}</div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-1 text-sm">
          <div className="text-xs uppercase tracking-wider text-gray-500 font-bold">Gate (R-049)</div>
          <div>success rate: <span className={successRate !== null && successRate !== undefined && successRate >= 0.6 ? 'text-emerald-300 font-mono' : 'text-amber-300 font-mono'}>{pct(successRate ?? null)}</span> (цель ≥ {pct(metrics?.targets.computer_use_success_rate_min ?? 0.6)})</div>
          <div>passed: {gateStats?.passed ?? 0} · blocked: {gateStats?.blocked ?? 0}</div>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-1 text-sm">
          <div className="text-xs uppercase tracking-wider text-gray-500 font-bold">Capabilities screen.*</div>
          <div className="flex flex-wrap gap-1">
            {(caps?.capabilities || []).map(c => (
              <span key={c.id} className={`px-1.5 py-0.5 rounded text-[10px] font-mono border ${c.level === 'critical' ? 'border-red-500/50 text-red-300' : 'border-cyan-500/40 text-cyan-300'}`} title={`${c.permission} / ${c.policy}`}>
                {c.id}
              </span>
            ))}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
          <div className="text-sm font-bold">Действие (через Gateway, R-018)</div>
          <div className="flex gap-2 flex-wrap">
            <select value={action} onChange={e => setAction(e.target.value)} className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs">
              {(actionNames.length ? actionNames : ['click']).map(a => (
                <option key={a} value={a}>{a}</option>
              ))}
            </select>
            <input value={token} onChange={e => setToken(e.target.value)} placeholder="confirmation token (после подтверждения)"
              className="flex-1 min-w-[180px] bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs font-mono" />
          </div>
          <textarea value={paramsText} onChange={e => setParamsText(e.target.value)} rows={3}
            className="w-full bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs font-mono" />
          <div className="flex gap-2 flex-wrap">
            <button onClick={runAction} disabled={busy} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gradient-to-r from-emerald-500 to-cyan-500 text-white disabled:opacity-50">
              ▶ Выполнить
            </button>
            <button onClick={runBatch} disabled={busy} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-700 hover:bg-gray-600 text-gray-200 disabled:opacity-50">
              ⛓ Batch
            </button>
            <button onClick={runGate} disabled={busy} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-700 hover:bg-gray-600 text-gray-200 disabled:opacity-50">
              👁 Gate pre-check
            </button>
            <button onClick={runAbort} className="px-3 py-1.5 rounded-lg text-xs font-bold bg-red-500/20 border border-red-500/50 text-red-300 hover:bg-red-500/30">
              🛑 Abort
            </button>
          </div>
          <textarea value={batchText} onChange={e => setBatchText(e.target.value)} rows={3} placeholder='steps: [{"action": "...", "params": {...}}]'
            className="w-full bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs font-mono" />
          <textarea value={gateStepText} onChange={e => setGateStepText(e.target.value)} rows={2} placeholder='step: {"action": "...", "target": "...", "critical": true}'
            className="w-full bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs font-mono" />
          {notice && <div className="text-xs text-amber-300">{notice}</div>}
          {result && (
            <pre className="text-[11px] bg-gray-950 border border-gray-800 rounded-lg p-2 overflow-auto max-h-48 text-gray-300">
              {JSON.stringify(result, null, 1).slice(0, 4000)}
            </pre>
          )}
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
          <div className="text-sm font-bold">Журнал (redacted, без содержимого ввода)</div>
          <div className="space-y-1 max-h-96 overflow-auto text-[11px] font-mono">
            {journal.length === 0 && <div className="text-gray-500">пусто</div>}
            {journal.slice().reverse().map((j: any, i: number) => (
              <div key={i} className={`border-l-2 pl-2 ${j.result === 'ok' ? 'border-emerald-500/60 text-gray-300' : 'border-red-500/60 text-red-300/80'}`}>
                {j.ts} · {j.action || '?'} → {j.result || '?'}{j.reason ? ` (${j.reason})` : ''}{j.backend ? ` · ${j.backend}` : ''}{j.point ? ` · @${j.point.join(',')}` : ''}
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* R-085: UIA-аудит (SCR-01) — какие приложения доступны через UI Automation, где нужен vision-fallback */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-2">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div className="text-sm font-bold">UIA-аудит (R-085 · SCR-01) — приложение → доступно</div>
          <div className="flex items-center gap-2 flex-wrap">
            {audit && (['comtypes', 'pywinauto', 'win32api'] as const).map(k => (
              <span key={k}>{chip(audit.backends[k], k)}</span>
            ))}
            <button
              onClick={() => void runUiaAudit()}
              disabled={auditBusy}
              title="Read-only enumeration UIA-дерева (без действий на экране) → data/screen/uia_audit.json"
              className="px-3 py-1.5 rounded-lg text-xs font-bold bg-violet-600/80 hover:bg-violet-500 text-white disabled:opacity-50"
            >
              {auditBusy ? '…' : 'Запустить аудит UIA'}
            </button>
          </div>
        </div>
        {audit?.report && (
          <div className="text-[11px] text-gray-400 font-mono">
            отчёт {audit.report_at} · apps {audit.summary?.apps_total} (yes {audit.summary?.accessible_yes} / partial {audit.summary?.accessible_partial} / no {audit.summary?.accessible_no}) · {audit.report_path}
          </div>
        )}
        {audit?.report && audit.report.apps.length > 0 && (
          <div className="overflow-auto max-h-56">
            <table className="w-full text-[11px] font-mono text-gray-300">
              <thead>
                <tr className="text-gray-500 text-left">
                  <th className="pr-2">приложение</th>
                  <th className="pr-2">доступно</th>
                  <th className="pr-2">узлов</th>
                  <th className="pr-2">интерактивных</th>
                  <th className="pr-2">vision-fallback</th>
                </tr>
              </thead>
              <tbody>
                {audit.report.apps.map((a, i) => (
                  <tr key={i} className="border-t border-gray-800">
                    <td className="pr-2" title={`${a.process} (pid ${a.pid ?? '?'}) class ${a.class_name}${a.error ? ' · ' + a.error : ''}`}>
                      {a.title || a.process || '?'}
                    </td>
                    <td className="pr-2">
                      <span className={a.accessible === 'yes' ? 'text-emerald-300' : a.accessible === 'partial' ? 'text-amber-300' : 'text-red-300'}>
                        {a.accessible}
                      </span>
                    </td>
                    <td className="pr-2">{a.nodes_scanned}{a.depth_limited ? ' (depth-limit)' : ''}</td>
                    <td className="pr-2">{a.interactive_total} {Object.entries(a.interactive).map(([k, v]) => `${k}:${v}`).join(' ')}</td>
                    <td className="pr-2">{a.vision_fallback ? 'да' : 'нет'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {audit?.report && audit.report.recommendations.length > 0 && (
          <ul className="text-[11px] text-amber-200/80 space-y-0.5 max-h-32 overflow-auto">
            {audit.report.recommendations.map((r, i) => <li key={i}>• {r}</li>)}
          </ul>
        )}
        {!audit?.report && <div className="text-[11px] text-gray-500">отчёта ещё нет — «Запустить аудит UIA» (на Windows с comtypes; иначе vision-fallback для всех target)</div>}
      </div>
    </div>
  );
}
