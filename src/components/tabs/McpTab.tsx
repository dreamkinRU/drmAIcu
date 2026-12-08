import { useCallback, useEffect, useState } from 'react';
import StatusChip from '../ui/StatusChip';
import DomainStatusPanel from '../ui/DomainStatusPanel';
import NoticeBanner from '../ui/NoticeBanner';
import {
  McpExportInfo,
  McpHealthRow,
  McpMetrics,
  McpPermissionRow,
  McpServerExportInfo,
  McpServerInfo,
  McpServerToolsInfo,
  McpServerUpsert,
  McpToolInfo,
  McpTransportKind,
} from '../../types';
import {
  approveCapabilityConfirmation,
  callExportedMcpTool,
  callMcpTool,
  deleteMcpSecret,
  deleteMcpServer,
  fetchMcpExport,
  fetchMcpHealthAll,
  fetchMcpMetrics,
  fetchMcpPermissions,
  fetchMcpSecretKeys,
  fetchMcpServers,
  fetchMcpServerExport,
  fetchMcpServerTools,
  fetchMcpTools,
  healthMcpServer,
  restartMcpServer,
  saveMcpPermissions,
  saveMcpSecrets,
  startMcpServer,
  stopMcpServer,
  upsertMcpServer,
} from '../../services/mcp';
import { usePoll } from '../../utils/poll';
import { callWithConfirmation } from '../../services/api';
import { usePrefs } from '../../utils/prefs';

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
  const [serverTools, setServerTools] = useState<McpServerToolsInfo | null>(null);
  const [serverExport, setServerExport] = useState<McpServerExportInfo | null>(null);
  const [exportCall, setExportCall] = useState<{ name: string; params: string; result: Record<string, unknown> | null } | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const [callTarget, setCallTarget] = useState<{ server: string; tool: string } | null>(null);
  const [callParams, setCallParams] = useState('{}');
  const [callResult, setCallResult] = useState<Record<string, unknown> | null>(null);
  const [draftPerms, setDraftPerms] = useState<Record<string, Record<string, string>>>({});
  const [healthAll, setHealthAll] = useState<Record<string, McpHealthRow> | null>(null);
  const [secretsOpen, setSecretsOpen] = useState<string | null>(null);
  const [secretKey, setSecretKey] = useState('');
  const [secretValue, setSecretValue] = useState('');
  const [draft, setDraft] = useState({ id: '', name: '', transport: 'stdio' as McpTransportKind, command: '', args: '', url: '', autostart: true });

  const refresh = useCallback(async () => {
    const [s, t, p, m, e, h, st, se] = await Promise.all([
      fetchMcpServers(),
      fetchMcpTools(),
      fetchMcpPermissions(),
      fetchMcpMetrics(),
      fetchMcpExport(),
      fetchMcpHealthAll(),
      fetchMcpServerTools(),
      fetchMcpServerExport(),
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
    if (h) setHealthAll(h);
    if (st) setServerTools(st);
    if (se) setServerExport(se);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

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

  const onExportCall = async () => {
    if (!exportCall) return;
    let args: Record<string, unknown> = {};
    try {
      const parsed = JSON.parse(exportCall.params || '{}');
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) args = parsed;
    } catch {
      setNotice({ kind: 'err', text: 'params — невалидный JSON-объект' });
      return;
    }
    setBusy(true);
    try {
      const r = await callExportedMcpTool(exportCall.name, args);
      setExportCall(c => (c ? { ...c, result: r } : c));
      const res = r?.result as { isError?: boolean } | undefined;
      const errMsg = (r?.error as { message?: string } | string | undefined);
      setNotice(res?.isError || (r?.error && !r.result)
        ? { kind: 'err', text: String(typeof errMsg === 'object' ? errMsg?.message : errMsg || 'isError') }
        : { kind: 'ok', text: `tool ${exportCall.name} выполнен (read-only export)` });
    } finally {
      setBusy(false);
    }
  };

  const onSavePerms = async (server: string) => {
    await run(() => saveMcpPermissions(server, draftPerms[server] || {}), `Permissions сохранены для ${server}`);
  };

  const onUpsert = async () => {
    const payload: McpServerUpsert = {
      id: draft.id.trim(),
      name: draft.name.trim() || undefined,
      transport: draft.transport,
      enabled: true,
      autostart: draft.autostart,
    };
    if (draft.transport === 'stdio') {
      payload.command = draft.command.trim();
      payload.args = draft.args.split(',').map(a => a.trim()).filter(Boolean);
    } else {
      payload.url = draft.url.trim();
    }
    await run(() => upsertMcpServer(payload), `Сервер ${payload.id} сохранён (servers.json)`);
    setDraft({ id: '', name: '', transport: 'stdio', command: '', args: '', url: '', autostart: true });
  };

  const onToggleSecrets = async (sid: string) => {
    if (secretsOpen === sid) {
      setSecretsOpen(null);
      return;
    }
    setSecretsOpen(sid);
    const keys = await fetchMcpSecretKeys(sid);
    if (keys) {
      setServers(prev => prev.map(s => (s.id === sid ? { ...s, secrets_keys: keys } : s)));
    }
  };

  const onSaveSecret = async (sid: string) => {
    if (!secretKey.trim() || !secretValue) return;
    const r = await saveMcpSecrets(sid, { [secretKey.trim()]: secretValue });
    setNotice(r.success ? { kind: 'ok', text: `Секрет ${secretKey.trim()} записан (только ключ в API)` } : { kind: 'err', text: String(r.error || 'ошибка') });
    setSecretKey('');
    setSecretValue('');
    await refresh();
  };

  const onDeleteSecret = async (sid: string, key: string) => {
    const r = await deleteMcpSecret(sid, key);
    setNotice(r.success ? { kind: 'ok', text: `Секрет ${key} удалён` } : { kind: 'err', text: String(r.error || 'ошибка') });
    await refresh();
  };

  const p50 = metrics?.mcp_tool_call_latency_p50;
  const p50Ok = p50 !== null && p50 !== undefined && p50 <= (metrics?.target_p50_ms ?? 150);

  return (
    <div className="space-y-6">
      <DomainStatusPanel title="Домен MCP (R-121) — servers / tools→capabilities / метрики" url="/api/mcp/domain/status" />
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">🔌 MCP — Model Context Protocol</h2>
          <p className="text-xs text-gray-400 mt-1">
            MCP-01..04 (R-042..R-045): внешние MCP-servers → capabilities Gateway; drmAIcu как MCP-server для IDE (stdio, read-only). R-079 (lane15): экспорт своих READ tools (drmai_*: диагностика/обновления/repos) внешним MCP-клиентам — только READ, fail closed.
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
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Серверы (внешние MCP, lane13 R-077/R-078)</h3>
        {servers.length === 0 && (
          <p className="text-xs text-gray-500">
            Нет серверов. Добавьте ниже или в <span className="font-mono">data/mcp/servers.json</span> (envelope STORAGE_CONTRACT, см. docs/MCP_INTEGRATION.md). SSE/streamable — только loopback (SSRF-guard).
          </p>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="py-1.5 pr-3">ID</th>
                <th className="py-1.5 pr-3">transport</th>
                <th className="py-1.5 pr-3">state / health</th>
                <th className="py-1.5 pr-3">tools</th>
                <th className="py-1.5 pr-3">secrets</th>
                <th className="py-1.5 pr-3">действия</th>
              </tr>
            </thead>
            <tbody>
              {servers.map(s => (
                <tr key={s.id} className="border-b border-gray-800/60">
                  <td className="py-1.5 pr-3 font-mono text-gray-200">{s.id}</td>
                  <td className="py-1.5 pr-3 text-gray-400">{s.transport}</td>
                  <td className="py-1.5 pr-3">
                    <StatusChip tone={STATE_TONE[s.state] || 'idle'} label={`state ${s.id}`}>
                      {s.state}{s.last_error ? `: ${s.last_error.slice(0, 80)}` : ''}
                    </StatusChip>
                    {healthAll?.[s.id] && (
                      <span className="ml-2 text-gray-500">
                        {healthAll[s.id].healthy ? `❤ ${healthAll[s.id].latency_ms} мс` : `✖ ${String(healthAll[s.id].error || healthAll[s.id].code || 'unhealthy').slice(0, 60)}`}
                      </span>
                    )}
                  </td>
                  <td className="py-1.5 pr-3 text-gray-400">{s.tools_count}</td>
                  <td className="py-1.5 pr-3 text-gray-400">
                    {(s.secrets_keys || []).length === 0 ? '—' : (s.secrets_keys || []).map(k => (
                      <span key={k} className="inline-flex items-center gap-1 mr-1 px-1.5 py-0.5 rounded bg-gray-800 text-gray-300 font-mono">
                        {k}
                        <button type="button" aria-label={`delete secret ${k}`} disabled={busy}
                          onClick={() => onDeleteSecret(s.id, k)}
                          className="text-red-400 hover:text-red-300 disabled:opacity-50">✖</button>
                      </span>
                    ))}
                  </td>
                  <td className="py-1.5 pr-3">
                    <div className="flex gap-1.5 flex-wrap">
                      <button type="button" disabled={busy} onClick={() => run(() => startMcpServer(s.id), `Сервер ${s.id} запущен`)}
                        className="px-2 py-1 rounded bg-emerald-600/80 hover:bg-emerald-500 text-white text-[11px] font-bold disabled:opacity-50">▶ Start</button>
                      <button type="button" disabled={busy} onClick={() => run(() => stopMcpServer(s.id), `Сервер ${s.id} остановлен`)}
                        className="px-2 py-1 rounded bg-gray-700 hover:bg-gray-600 text-gray-200 text-[11px] font-bold disabled:opacity-50">■ Stop</button>
                      <button type="button" disabled={busy} onClick={() => run(() => callWithConfirmation((tok) => restartMcpServer(s.id, tok), `Перезапустить MCP-сервер ${s.id}?`), `Сервер ${s.id} перезапущен`)}
                        className="px-2 py-1 rounded bg-cyan-700/80 hover:bg-cyan-600 text-white text-[11px] font-bold disabled:opacity-50">⟳ Restart</button>
                      <button type="button" disabled={busy} onClick={async () => {
                        const r = await healthMcpServer(s.id);
                        setNotice(r.healthy ? { kind: 'ok', text: `${s.id}: healthy, ${r.latency_ms} мс` } : { kind: 'warn', text: `${s.id}: ${r.error || r.state || 'unhealthy'}` });
                        await refresh();
                      }}
                        className="px-2 py-1 rounded bg-cyan-700/80 hover:bg-cyan-600 text-white text-[11px] font-bold disabled:opacity-50">❤ Health</button>
                      <button type="button" disabled={busy} onClick={() => onToggleSecrets(s.id)}
                        className="px-2 py-1 rounded bg-amber-700/80 hover:bg-amber-600 text-white text-[11px] font-bold disabled:opacity-50">🔑 Secrets</button>
                      <button type="button" disabled={busy} onClick={() => run(() => deleteMcpServer(s.id), `Сервер ${s.id} удалён из servers.json`)}
                        className="px-2 py-1 rounded bg-red-800/80 hover:bg-red-700 text-white text-[11px] font-bold disabled:opacity-50">✖</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {secretsOpen && (
          <div className="rounded-lg border border-amber-500/40 bg-amber-500/5 p-3 space-y-2">
            <div className="text-xs font-bold text-amber-300">
              Секреты {secretsOpen} — хранятся в data/plugins/secrets/mcp.{secretsOpen}.secrets.json (0600); в API/логи попадают только ключи (SEC-02)
            </div>
            <div className="flex gap-2 flex-wrap items-center">
              <input value={secretKey} onChange={e => setSecretKey(e.target.value)} placeholder="KEY (env/headers ref)"
                aria-label="secret key"
                className="rounded bg-gray-950 border border-gray-700 text-gray-200 text-xs font-mono px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400" />
              <input value={secretValue} onChange={e => setSecretValue(e.target.value)} placeholder="value (write-only)" type="password"
                aria-label="secret value"
                className="rounded bg-gray-950 border border-gray-700 text-gray-200 text-xs font-mono px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400" />
              <button type="button" disabled={busy || !secretKey.trim() || !secretValue} onClick={() => onSaveSecret(secretsOpen)}
                className="px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-50">Записать</button>
            </div>
          </div>
        )}

        <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3 space-y-2">
          <div className="text-xs font-bold text-gray-300">Добавить / обновить внешний MCP-сервер (POST /api/mcp/servers, envelope servers.json)</div>
          <div className="flex gap-2 flex-wrap items-center">
            <input value={draft.id} onChange={e => setDraft(d => ({ ...d, id: e.target.value }))} placeholder="id (a-z0-9_-)"
              aria-label="new server id"
              className="w-32 rounded bg-gray-900 border border-gray-700 text-gray-200 text-xs font-mono px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" />
            <input value={draft.name} onChange={e => setDraft(d => ({ ...d, name: e.target.value }))} placeholder="name"
              aria-label="new server name"
              className="w-36 rounded bg-gray-900 border border-gray-700 text-gray-200 text-xs px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" />
            <select value={draft.transport} aria-label="new server transport"
              onChange={e => setDraft(d => ({ ...d, transport: e.target.value as McpTransportKind }))}
              className="bg-gray-900 border border-gray-700 rounded px-2 py-1.5 text-gray-200 text-xs">
              <option value="stdio">stdio</option>
              <option value="sse">sse (loopback)</option>
              <option value="streamable">streamable (loopback)</option>
            </select>
            {draft.transport === 'stdio' ? (
              <>
                <input value={draft.command} onChange={e => setDraft(d => ({ ...d, command: e.target.value }))} placeholder="command"
                  aria-label="new server command"
                  className="w-40 rounded bg-gray-900 border border-gray-700 text-gray-200 text-xs font-mono px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" />
                <input value={draft.args} onChange={e => setDraft(d => ({ ...d, args: e.target.value }))} placeholder="args, через запятую"
                  aria-label="new server args"
                  className="w-48 rounded bg-gray-900 border border-gray-700 text-gray-200 text-xs font-mono px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" />
              </>
            ) : (
              <input value={draft.url} onChange={e => setDraft(d => ({ ...d, url: e.target.value }))} placeholder="http://127.0.0.1:PORT/mcp (loopback)"
                aria-label="new server url"
                className="w-64 rounded bg-gray-900 border border-gray-700 text-gray-200 text-xs font-mono px-2 py-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400" />
            )}
            <label className="text-xs text-gray-400 flex items-center gap-1">
              <input type="checkbox" checked={draft.autostart} onChange={e => setDraft(d => ({ ...d, autostart: e.target.checked }))} />
              autostart
            </label>
            <button type="button" disabled={busy || !draft.id.trim() || (draft.transport === 'stdio' ? !draft.command.trim() : !draft.url.trim())}
              onClick={onUpsert}
              className="px-3 py-1.5 rounded-lg text-xs font-bold bg-cyan-700 hover:bg-cyan-600 text-white disabled:opacity-50">
              + Сервер
            </button>
          </div>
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

      <section className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <h3 className="text-sm font-bold text-cyan-300 uppercase tracking-wider">Экспортируемые READ tools — R-079 (lane15)</h3>
        {serverTools ? (
          <div className="space-y-2">
            <p className="text-xs text-gray-400">
              drmAIcu как MCP-сервер: только READ (fail closed; stage: {serverTools.stage}). Transports: stdio <span className="font-mono text-gray-200">{serverExport?.transports.stdio.command} {serverExport?.transports.stdio.args.join(' ')}</span> · HTTP <span className="font-mono text-gray-200">{serverExport?.transports.http.rpc}</span> · SSE <span className="font-mono text-gray-200">{serverExport?.transports.http.sse}</span> · protocol {serverExport?.protocol_version}. Tools: {serverTools.tools_count}.
            </p>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-gray-500 border-b border-gray-800">
                    <th className="py-1.5 pr-3">tool</th>
                    <th className="py-1.5 pr-3">capability</th>
                    <th className="py-1.5 pr-3">class</th>
                    <th className="py-1.5 pr-3">source</th>
                    <th className="py-1.5 pr-3"></th>
                  </tr>
                </thead>
                <tbody>
                  {serverTools.tools.map(t => (
                    <tr key={t.name} className="border-b border-gray-800/60">
                      <td className="py-1.5 pr-3 font-mono text-gray-200" title={t.description}>{t.name}</td>
                      <td className="py-1.5 pr-3 font-mono text-gray-400">{t.capability}</td>
                      <td className="py-1.5 pr-3"><StatusChip tone={LEVEL_TONE[t.cls] || 'ok'} label={`cls ${t.name}`}>{t.cls}</StatusChip></td>
                      <td className="py-1.5 pr-3 text-gray-500">{t.source}</td>
                      <td className="py-1.5 pr-3">
                        <button type="button" disabled={busy}
                          onClick={() => setExportCall({ name: t.name, params: '{}', result: null })}
                          className="px-2 py-1 rounded bg-indigo-600/80 hover:bg-indigo-500 text-white text-[11px] font-bold disabled:opacity-50">
                          Вызвать</button>
                      </td>
                    </tr>
                  ))}
                  {serverTools.tools.length === 0 && (
                    <tr><td colSpan={5} className="py-2 text-gray-500">Нет экспортируемых tools (Capability Gateway недоступен).</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            {exportCall && (
              <div className="rounded-lg border border-indigo-500/40 bg-indigo-500/5 p-3 space-y-2">
                <div className="text-xs font-bold text-indigo-300">
                  tools/call {exportCall.name} через POST /api/mcp/rpc (read-only export; WRITE/CRITICAL не экспортируются)
                </div>
                <textarea
                  value={exportCall.params}
                  onChange={e => setExportCall(c => (c ? { ...c, params: e.target.value } : c))}
                  rows={3}
                  aria-label="export tool params JSON"
                  className="w-full rounded bg-gray-950 border border-gray-700 text-gray-200 text-xs font-mono p-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
                  placeholder='{"path": "/abs/repo"}'
                />
                <div className="flex gap-2">
                  <button type="button" onClick={onExportCall} disabled={busy}
                    className="px-3 py-1.5 rounded-lg text-xs font-bold bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50">
                    ▶ Выполнить</button>
                </div>
                {exportCall.result && (
                  <pre className="text-[11px] text-gray-300 bg-gray-950 rounded p-2 overflow-x-auto max-h-48">{JSON.stringify(exportCall.result, null, 2)}</pre>
                )}
              </div>
            )}
          </div>
        ) : (
          <p className="text-xs text-gray-500">Загрузка…</p>
        )}
      </section>
    </div>
  );
}
