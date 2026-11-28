import { useCallback, useEffect, useState } from 'react';
import StatusChip from '../ui/StatusChip';
import NoticeBanner from '../ui/NoticeBanner';
import {
  McpExportInfo,
  McpMetrics,
  McpPermissionRow,
  McpServerInfo,
  McpToolInfo,
} from '../../types';
import {
  approveCapabilityConfirmation,
  callMcpTool,
  fetchMcpExport,
  fetchMcpMetrics,
  fetchMcpPermissions,
  fetchMcpServers,
  fetchMcpTools,
  healthMcpServer,
  saveMcpPermissions,
  startMcpServer,
  stopMcpServer,
} from '../../services/mcp';

type Notice = { kind: 'ok' | 'warn' | 'err'; text: string } | null;

const LEVEL_TONE: Record<string, 'ok' | 'warn' | 'err'> = {
  read: 'ok',
  write: 'warn',
  critical: 'err',
};

const STATE_TONE: Record<string, 'ok' | 'warn' | 'err' | 'info' | 'idle'> = {
  running: 'ok',
  connecting: 'info',
  stopped: 'idle',
  error: 'err',
};

export default function McpTab() {
  const [servers, setServers] = useState<McpServerInfo[]>([]);
  const [tools, setTools] = useState<McpToolInfo[]>([]);
  const [rows, setRows] = useState<McpPermissionRow[]>([]);
  const [metrics, setMetrics] = useState<McpMetrics | null>(null);
  const [exportInfo, setExportInfo] = useState<McpExportInfo | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const [callTarget, setCallTarget] = useState<{ server: string; tool: string } | null>(null);
  const [callParams, setCallParams] = useState('{}');
  const [callResult, setCallResult] = useState<Record<string, unknown> | null>(null);
  const [draftPerms, setDraftPerms] = useState<Record<string, Record<string, string>>>({});

  const refresh = useCallback(async () => {
    const [s, t, p, m, e] = await Promise.all([
      fetchMcpServers(),
      fetchMcpTools(),
      fetchMcpPermissions(),
      fetchMcpMetrics(),
      fetchMcpExport(),
    ]);
    if (s) setServers(s);
    if (t) setTools(t);
    if (p) {
      setRows(p.rows);
      const draft: Record<string, Record<string, string>> = {};
      for (const r of p.rows) {
        draft[r.server] = draft[r.server] || {};
        draft[r.server][r.tool] = r.cls;
      }
      setDraftPerms(draft);
    }
    if (m) setMetrics(m);
    if (e) setExportInfo(e);
  }, []);

  useEffect(() => {
    refresh();
    const iv = setInterval(refresh, 15000);
    return () => clearInterval(iv);
  }, [refresh]);

  const run = async (fn: () => Promise<{ success: boolean; error?: string }>, okText: string) => {
    setBusy(true);
    try {
      const r = await fn();
      setNotice(r.success ? { kind: 'ok', text: okText } : { kind: 'err', text: r.error || 'ошибка' });
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  const onCall = async () => {
    if (!callTarget) return;
    let params: Record<string, unknown> = {};
    try {
      const parsed = JSON.parse(callParams || '{}');
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) params = parsed;
    } catch {
      setNotice({ kind: 'err', text: 'params — невалидный JSON-объект' });
      return;
    }
    setBusy(true);
    try {
      const r = await callMcpTool(callTarget.server, callTarget.tool, params);
      setCallResult(r);
      if (r.status === 'confirmation_required') {
        setNotice({ kind: 'warn', text: `Требуется подтверждение (${r.permission}): подтвердите в разделе вызова или через /api/agents/capabilities/confirmations` });
      } else if (r.success) {
        setNotice({ kind: 'ok', text: 'MCP tool выполнен' });
      } else {
        setNotice({ kind: 'err', text: String(r.error || r.code || 'ошибка') });
      }
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  const onApprove = async () => {
    const cid = callResult && typeof callResult.confirmation === 'object'
      ? (callResult.confirmation as { id?: string }).id
      : undefined;
    if (!cid || !callTarget) return;
    setBusy(true);
    try {
      const r = await approveCapabilityConfirmation(cid);
      setCallResult(r);
      setNotice(r.success ? { kind: 'ok', text: 'Подтверждено, операция выполнена' } : { kind: 'err', text: String((r as { error?: string }).error || 'ошибка') });
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  const onSavePerms = async (server: string) => {
    await run(() => saveMcpPermissions(server, draftPerms[server] || {}), `Permissions сохранены для ${server}`);
  };

  const p50 = metrics?.mcp_tool_call_latency_p50;
  const p50Ok = p50 !== null && p50 !== undefined && p50 <= (metrics?.target_p50_ms ?? 150);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">🔌 MCP — Model Context Protocol</h2>
          <p className="text-xs text-gray-400 mt-1">
            MCP-01..04 (R-042..R-045): внешние MCP-servers → capabilities Gateway; drmAIcu как MCP-server для IDE (stdio, read-only).
            Конфиг серверов: <span className="font-mono">data/mcp/servers.json</span>. SSE/streamable — только loopback; default CRITICAL для MCP tools.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {metrics && (
            <StatusChip tone={p50Ok ? 'ok' : 'warn'} label="mcp_tool_call_latency_p50">
              p50: {p50 ?? '—'} мс (цель ≤ {metrics.target_p50_ms} мс) · вызовов: {metrics.mcp_tool_call_count}
            </StatusChip>
          )}
          <button
            type="button"
            onClick={refresh}
            disabled={busy}
            className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-700 hover:bg-gray-600 text-gray-200 disabled:opacity-50"
          >
            ⟳ Обновить
          </button>
        </div>
      </div>

      {notice && <NoticeBanner kind={notice.kind} onDismiss={() => setNotice(null)}>{notice.text}</NoticeBanner>}

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Серверы (внешние MCP)</h3>
        {servers.length === 0 && (
          <p className="text-xs text-gray-500">Нет настроенных серверов. Добавьте запись в <span className="font-mono">data/mcp/servers.json</span> (см. docs/MCP_INTEGRATION.md).</p>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">ID</th>
                <th className="py-1.5 pr-3">transport</th>
                <th className="py-1.5 pr-3">state</th>
                <th className="py-1.5 pr-3">tools</th>
                <th className="py-1.5 pr-3">действия</th>
              </tr>
            </thead>
            <tbody>
              {servers.map(s => (
                <tr key={s.id} className="border-b border-gray-800/60">
                  <td className="py-1.5 pr-3 font-mono text-gray-200">{s.id}</td>
                  <td className="py-1.5 pr-3 text-gray-400">{s.transport}</td>
                  <td className="py-1.5 pr-3">
                    <StatusChip tone={STATE_TONE[s.state] || 'idle'} label={`state ${s.id}`}>{s.state}{s.last_error ? `: ${s.last_error.slice(0, 80)}` : ''}</StatusChip>
                  </td>
                  <td className="py-1.5 pr-3 text-gray-400">{s.tools_count}</td>
                  <td className="py-1.5 pr-3">
                    <div className="flex gap-1.5">
                      <button type="button" disabled={busy} onClick={() => run(() => startMcpServer(s.id), `Сервер ${s.id} запущен`)}
                        className="px-2 py-1 rounded bg-emerald-600/80 hover:bg-emerald-500 text-white text-[11px] font-bold disabled:opacity-50">▶ Start</button>
                      <button type="button" disabled={busy} onClick={() => run(() => stopMcpServer(s.id), `Сервер ${s.id} остановлен`)}
                        className="px-2 py-1 rounded bg-gray-700 hover:bg-gray-600 text-gray-200 text-[11px] font-bold disabled:opacity-50">■ Stop</button>
                      <button type="button" disabled={busy} onClick={async () => {
                        const r = await healthMcpServer(s.id);
                        setNotice(r.healthy ? { kind: 'ok', text: `${s.id}: healthy, ${r.latency_ms} мс` } : { kind: 'warn', text: `${s.id}: ${r.error || r.state || 'unhealthy'}` });
                      }}
                        className="px-2 py-1 rounded bg-cyan-700/80 hover:bg-cyan-600 text-white text-[11px] font-bold disabled:opacity-50">♥ Health</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Tools → capabilities Gateway</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">server.tool</th>
                <th className="py-1.5 pr-3">capability</th>
                <th className="py-1.5 pr-3">level</th>
                <th className="py-1.5 pr-3">policy</th>
                <th className="py-1.5 pr-3"></th>
              </tr>
            </thead>
            <tbody>
              {tools.map(t => (
                <tr key={t.capability} className="border-b border-gray-800/60">
                  <td className="py-1.5 pr-3 font-mono text-gray-200">{t.server}.{t.tool}</td>
                  <td className="py-1.5 pr-3 font-mono text-gray-400">{t.capability}</td>
                  <td className="py-1.5 pr-3"><StatusChip tone={LEVEL_TONE[t.level] || 'idle'} label={`level ${t.capability}`}>{t.level}</StatusChip></td>
                  <td className="py-1.5 pr-3 text-gray-400">{t.policy}</td>
                  <td className="py-1.5 pr-3">
                    <button type="button" disabled={busy || t.server_state !== 'running'}
                      onClick={() => { setCallTarget({ server: t.server, tool: t.tool }); setCallResult(null); setCallParams('{}'); }}
                      className="px-2 py-1 rounded bg-indigo-600/80 hover:bg-indigo-500 text-white text-[11px] font-bold disabled:opacity-50">Вызвать</button>
                  </td>
                </tr>
              ))}
              {tools.length === 0 && (
                <tr><td colSpan={5} className="py-2 text-gray-500">Нет tools — запустите сервер.</td></tr>
              )}
            </tbody>
          </table>
        </div>

        {callTarget && (
          <div className="rounded-lg border border-indigo-500/40 bg-indigo-500/5 p-3 space-y-2">
            <div className="text-xs font-bold text-indigo-300">Вызов {callTarget.server}.{callTarget.tool} (через Gateway: READ auto, WRITE/CRITICAL → confirmation)</div>
            <textarea
              value={callParams}
              onChange={e => setCallParams(e.target.value)}
              rows={3}
              aria-label="params JSON"
              className="w-full rounded bg-gray-950 border border-gray-700 text-gray-200 text-xs font-mono p-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
              placeholder='{"path": "README.md"}'
            />
            <div className="flex gap-2">
              <button type="button" onClick={onCall} disabled={busy}
                className="px-3 py-1.5 rounded-lg text-xs font-bold bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50">▶ Выполнить</button>
              {callResult?.status === 'confirmation_required' && (
                <button type="button" onClick={onApprove} disabled={busy}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-50">✅ Approve (confirmation)</button>
              )}
            </div>
            {callResult && (
              <pre className="text-[11px] text-gray-300 bg-gray-950 rounded p-2 overflow-x-auto max-h-48">{JSON.stringify(callResult, null, 2)}</pre>
            )}
          </div>
        )}
      </section>

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Permissions bridge (MCP ↔ Gateway)</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">tool</th>
                <th className="py-1.5 pr-3">permission</th>
                <th className="py-1.5 pr-3">класс</th>
                <th className="py-1.5 pr-3">synced</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(r => (
                <tr key={r.capability} className="border-b border-gray-800/60">
                  <td className="py-1.5 pr-3 font-mono text-gray-200">{r.server}.{r.tool}</td>
                  <td className="py-1.5 pr-3 font-mono text-gray-400">{r.permission}</td>
                  <td className="py-1.5 pr-3">
                    <select
                      aria-label={`class ${r.tool}`}
                      value={draftPerms[r.server]?.[r.tool] || r.cls}
                      onChange={e => setDraftPerms(prev => ({ ...prev, [r.server]: { ...(prev[r.server] || {}), [r.tool]: e.target.value } }))}
                      className="bg-gray-950 border border-gray-700 rounded px-1.5 py-1 text-gray-200"
                    >
                      <option value="read">read</option>
                      <option value="write">write</option>
                      <option value="critical">critical</option>
                    </select>
                  </td>
                  <td className="py-1.5 pr-3">
                    <StatusChip tone={r.synced ? 'ok' : 'err'} label={`synced ${r.capability}`}>{r.synced ? 'synced' : 'drift'}</StatusChip>
                    <button type="button" disabled={busy} onClick={() => onSavePerms(r.server)}
                      className="ml-2 px-2 py-1 rounded bg-gray-700 hover:bg-gray-600 text-gray-200 text-[11px] font-bold disabled:opacity-50">Сохранить ({r.server})</button>
                  </td>
                </tr>
              ))}
              {rows.length === 0 && (
                <tr><td colSpan={4} className="py-2 text-gray-500">Нет зарегистрированных MCP tools.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Экспорт drmAIcu как MCP-server (IDE)</h3>
        {exportInfo ? (
          <div className="space-y-2">
            <p className="text-xs text-gray-400">{exportInfo.notes} Команда: <span className="font-mono text-gray-200">{exportInfo.entry.command} {exportInfo.entry.args.join(' ')}</span> (cwd: <span className="font-mono">{exportInfo.entry.cwd}</span>)</p>
            <pre className="text-[11px] text-gray-300 bg-gray-950 rounded p-2 overflow-x-auto max-h-48">{JSON.stringify(exportInfo.ide_config, null, 2)}</pre>
          </div>
        ) : (
          <p className="text-xs text-gray-500">Загрузка…</p>
        )}
      </section>
    </div>
  );
}
