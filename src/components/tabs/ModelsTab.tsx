import { useCallback, useEffect, useState } from 'react';
import { OllamaModel, TabId, ModelPurpose, RegistryMatrixRow, ResourceView, ManagerView, ManagerJob, BenchView, BenchHistoryEntry, AdvisorOverview, AdvisorRecommendation } from '../../types';
import { usePoll } from '../../utils/poll';
import { usePrefs } from '../../utils/prefs';
import { callWithConfirmation } from '../../services/api';

// AI-02 (R-019): read-only метрики запусков по моделям (/api/providers/protocols -> runs)
interface ModelRunMetric {
  mode: string;
  provider: string;
  model: string;
  elapsed_sec: number;
  ttft_sec: number;
  tokens: number;
  tps: number;
}

interface ModelsTabProps {
  ollamaStatus: 'checking' | 'online' | 'offline';
  newModelName: string;
  setNewModelName: (name: string) => void;
  isPulling: boolean;
  pullModel: () => void;
  installedModels: OllamaModel[];
  setConsolePrompt: (updater: (prev: string) => string) => void;
  setActiveTab: (tab: TabId) => void;
}

export default function ModelsTab({
  ollamaStatus, newModelName, setNewModelName, isPulling, pullModel,
  installedModels, setConsolePrompt, setActiveTab,
}: ModelsTabProps) {
  const [gwModels, setGwModels] = useState<string[] | null>(null);
  const [gwBusy, setGwBusy] = useState(false);
  // AI-02 (R-019): TTFT/TPS по моделям из последних запусков
  const [runMetrics, setRunMetrics] = useState<ModelRunMetric[]>([]);

  const loadRunMetrics = useCallback(async () => {
    try {
      const res = await fetch('/api/providers/protocols?limit=50');
      const j = await res.json();
      if (j?.success && Array.isArray(j.runs)) setRunMetrics(j.runs as ModelRunMetric[]);
    } catch {
      /* метрики недоступны */
    }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void loadRunMetrics(); }, prefs.modelsPollSec * 1000);

  // агрегация по модели: последний запуск (TTFT/elapsed/tps)
  const perModel = new Map<string, ModelRunMetric>();
  for (const r of runMetrics) {
    perModel.set(`${r.provider}/${r.model}`, r);
  }

  const listViaGateway = async () => {
    setGwBusy(true);
    try {
      const res = await fetch('/api/agents/capabilities/exec', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ capability: 'models.list', params: { provider: 'ollama' } }),
      });
      const j = await res.json();
      if (j?.success && j.status === 'done') {
        setGwModels((j.result?.models || []).map((m: { name: string }) => m.name));
      } else {
        setGwModels(null);
      }
    } catch {
      setGwModels(null);
    } finally {
      setGwBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <h2 className="text-2xl font-bold">🧠 Управление моделями Ollama</h2>

      <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-6">
        <h3 className="text-lg font-bold mb-4">📥 Скачать новую модель</h3>
        <div className="flex gap-3">
          <input
            type="text"
            value={newModelName}
            onChange={(e) => setNewModelName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                pullModel();
              }
            }}
            placeholder="Например: qwen2.5-coder:1.5b"
            className="flex-1 px-4 py-3 rounded-lg bg-gray-800 border border-gray-700 text-white text-sm focus:border-emerald-500 focus:outline-none font-mono"
            disabled={isPulling}
          />
          <button
            onClick={pullModel}
            disabled={isPulling || !newModelName.trim()}
            className={`px-6 py-3 rounded-lg font-bold text-sm transition-all whitespace-nowrap ${
              isPulling
                ? 'bg-gray-700 text-gray-500 cursor-not-allowed'
                : 'bg-emerald-500 hover:bg-emerald-600 text-white'
            }`}
          >
            {isPulling ? '⏳ Загрузка...' : '📥 Скачать'}
          </button>
        </div>
        <p className="text-xs text-gray-500 mt-2">
          💡 Популярные: qwen2.5-coder:1.5b, qwen2.5-coder:14b, llama3.2, mistral, phi3
        </p>
      </div>

      <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-6">
        <h3 className="text-lg font-bold mb-4">📦 Установленные модели ({installedModels.length})</h3>
        {installedModels.length === 0 ? (
          <p className="text-gray-500 text-center py-8">
            {ollamaStatus === 'online' ? 'Нет моделей' : 'Ollama не запущена'}
          </p>
        ) : (
          <div className="grid md:grid-cols-2 gap-3">
            {installedModels.map((m, idx) => (
              <div
                key={idx}
                className="flex justify-between items-center p-4 rounded-lg bg-gray-800/50 border border-gray-700"
              >
                <div>
                  <span className="font-mono text-sm text-emerald-400 font-bold">{m.name}</span>
                  <p className="text-xs text-gray-500 mt-1">Размер: {m.size_gb} GB</p>
                </div>
                <button
                  onClick={() => {
                    setConsolePrompt(prev => prev + (prev ? '\n' : '') + `// Использую модель: ${m.name}`);
                    setActiveTab('console');
                  }}
                  className="px-3 py-1.5 rounded bg-gray-700 hover:bg-emerald-500/20 text-gray-300 hover:text-emerald-400 text-xs font-bold"
                >
                  ▶ Использовать
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-cyan-700/50 bg-gray-900/50 p-6 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-lg font-bold">🛡 models.list через Capability Gateway (AI-01, read-only)</h3>
          <button
            type="button"
            onClick={listViaGateway}
            disabled={gwBusy}
            className="px-4 py-2 rounded-lg text-xs font-bold bg-cyan-900/60 hover:bg-cyan-800/60 border border-cyan-700/60 text-cyan-300 disabled:opacity-50"
          >
            {gwBusy ? '⏳ …' : '↻ Список через gateway'}
          </button>
        </div>
        {gwModels && (
          <p className="text-xs text-gray-400 font-mono">
            {gwModels.length > 0 ? gwModels.join(', ') : 'моделей нет (Ollama offline?)'}
          </p>
        )}
      </div>

      {perModel.size > 0 && (
        <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-6">
          <h3 className="text-lg font-bold mb-4">⏱ Метрики моделей (TTFT, AI-02)</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono">
              <thead>
                <tr className="text-gray-500 text-left">
                  <th className="pr-3 py-1">модель</th>
                  <th className="pr-3 py-1">режим</th>
                  <th className="pr-3 py-1">TTFT</th>
                  <th className="pr-3 py-1">elapsed</th>
                  <th className="pr-3 py-1">tps</th>
                </tr>
              </thead>
              <tbody>
                {Array.from(perModel.values()).slice(-10).map(r => (
                  <tr key={`${r.provider}/${r.model}`} className="border-t border-gray-800/70 text-gray-300">
                    <td className="pr-3 py-1 text-emerald-400">{r.provider}/{r.model}</td>
                    <td className="pr-3 py-1">{r.mode}</td>
                    <td className="pr-3 py-1 text-cyan-300">{r.ttft_sec}s</td>
                    <td className="pr-3 py-1">{r.elapsed_sec}s</td>
                    <td className="pr-3 py-1">{r.tps}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <RegistryPanel />
      <ResourcesPanel />
      <ManagerPanel />
      <BenchPanel />
      <AdvisorPanel />
    </div>
  );
}

// lane17 LOCAL-CORE (issue #137): R-072 модельный реестр (UI-редактор: размер/квант/назначения/last used)
// + R-071 ресурсы (VRAM, claims, приоритеты потребителей через ResourceGovernor; unsupported ≠ 0).
const MODEL_PURPOSES_ALL: ModelPurpose[] = ['chat', 'vision', 'stt', 'tts', 'code'];

function ResourcesPanel() {
  const [res, setRes] = useState<ResourceView | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/models/resources');
      const j = await r.json();
      if (j?.success) setRes(j.resources as ResourceView);
    } catch { /* нет данных */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.modelsPollSec * 1000);

  if (!res) return null;
  const prio = Object.entries(res.consumer_priority).sort((a, b) => a[1] - b[1]).map(([k]) => k).join(' > ');
  return (
    <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-6 space-y-3">
      <h3 className="text-lg font-bold">🧠 Ресурсы / VRAM (R-071, LOC-04)</h3>
      {res.vram.supported ? (
        <div className="space-y-1">
          <div className="flex justify-between text-xs font-mono text-gray-300">
            <span>VRAM: {res.vram.used_gb} / {res.vram.total_gb} GB занято</span>
            <span className="text-emerald-400">free {res.vram.free_gb} GB</span>
          </div>
          <div className="h-2 rounded bg-gray-800 overflow-hidden">
            <div
              className="h-full bg-emerald-500/70"
              style={{ width: `${Math.min(100, Math.round(((res.vram.used_gb || 0) / (res.vram.total_gb || 1)) * 100))}%` }}
            />
          </div>
          {res.vram_occupied_claims_gb > 0 && (
            <p className="text-xs text-amber-300 font-mono">claims: {res.vram_occupied_claims_gb} GB · free после claims: {res.vram_free_after_claims_gb} GB</p>
          )}
        </div>
      ) : (
        <p className="text-xs text-gray-500 font-mono">VRAM недоступен (unsupported ≠ 0, OBS-01) — значения null, admit fail-open</p>
      )}
      <p className="text-xs text-gray-400">Приоритеты потребителей: <span className="font-mono text-gray-200">{prio}</span>
        {res.governor && <> · ResourceGovernor: ≤ {res.governor.max_concurrent_calls} параллельных вызовов, воркеров {res.governor.worker_count}/{res.governor.max_workers}</>}
      </p>
      {res.claims.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead><tr className="text-gray-500 text-left"><th className="pr-3 py-1">claim</th><th className="pr-3 py-1">consumer</th><th className="pr-3 py-1">модель</th><th className="pr-3 py-1">VRAM GB</th></tr></thead>
            <tbody>
              {res.claims.map(c => (
                <tr key={c.id} className="border-t border-gray-800/70 text-gray-300">
                  <td className="pr-3 py-1">{c.id}</td>
                  <td className="pr-3 py-1">{c.consumer}</td>
                  <td className="pr-3 py-1">{c.model}</td>
                  <td className="pr-3 py-1">{c.vram_gb}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function RegistryPanel() {
  const [rows, setRows] = useState<RegistryMatrixRow[]>([]);
  const [stats, setStats] = useState<Record<string, number> | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [draft, setDraft] = useState<Record<string, { quant: string; purposes: ModelPurpose[] }>>({});

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/models/registry');
      const j = await r.json();
      if (j?.success) {
        setRows(j.matrix_models as RegistryMatrixRow[]);
        setStats(j.registry_stats || null);
      }
    } catch { /* нет данных */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.modelsPollSec * 1000);

  const keyOf = (r: RegistryMatrixRow) => `${r.provider}/${r.model}`;

  const getDraft = (r: RegistryMatrixRow) => draft[keyOf(r)] || {
    quant: r.quant || '',
    purposes: (r.purposes || []) as ModelPurpose[],
  };

  const setDraftField = (r: RegistryMatrixRow, patch: Partial<{ quant: string; purposes: ModelPurpose[] }>) => {
    setDraft(prev => ({ ...prev, [keyOf(r)]: { ...getDraft(r), ...patch } }));
  };

  const togglePurpose = (r: RegistryMatrixRow, p: ModelPurpose) => {
    const cur = getDraft(r).purposes;
    setDraftField(r, { purposes: cur.includes(p) ? cur.filter(x => x !== p) : [...cur, p] });
  };

  const saveRow = async (r: RegistryMatrixRow) => {
    setBusy(true);
    setMsg('');
    try {
      const d = getDraft(r);
      const res = await fetch('/api/models/registry/upsert', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          provider: r.provider,
          model: r.model,
          size_gb: r.size_gb ?? undefined,
          quant: d.quant || undefined,
          purposes: d.purposes,
        }),
      });
      const j = await res.json();
      setMsg(j?.success ? `💾 ${keyOf(r)} сохранено` : '⚠ ' + (j?.error || ('HTTP ' + res.status)));
      await load();
    } catch (e: any) {
      setMsg('⚠ ' + String(e?.message || e));
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 5000);
    }
  };

  const removeRow = async (r: RegistryMatrixRow) => {
    setBusy(true);
    try {
      await callWithConfirmation(async (tok) => {
        const res = await fetch('/api/models/registry/remove', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ provider: r.provider, model: r.model, confirmation_token: tok || undefined }),
        });
        return await res.json();
      }, `Удалить ${r.provider}/${r.model} из реестра?`);
      await load();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-xl border border-violet-700/50 bg-gray-900/50 p-6 space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-bold">🗂 Реестр моделей (R-072, LOC-05)</h3>
        <button type="button" onClick={load} disabled={busy}
          className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-200 disabled:opacity-50">
          ⟳ Обновить
        </button>
      </div>
      {stats && (
        <p className="text-[11px] text-gray-500 font-mono">
          моделей в реестре: {stats.models} (local {stats.local_models}) · Σ размер {stats.total_size_gb} GB · Σ использований {stats.total_usage_count}
        </p>
      )}
      {msg && <p className="text-[11px] text-cyan-300 font-mono">{msg}</p>}
      {rows.length === 0 ? (
        <p className="text-xs text-gray-500">Реестр пуст — нажмите «Probe локальных» во вкладке Провайдеры, чтобы заполнить из локальных серверов.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-gray-500 text-left">
                <th className="pr-3 py-1">модель</th>
                <th className="pr-3 py-1">kind</th>
                <th className="pr-3 py-1">size GB</th>
                <th className="pr-3 py-1">квант</th>
                <th className="pr-3 py-1">назначения</th>
                <th className="pr-3 py-1">last used</th>
                <th className="pr-3 py-1">uses</th>
                <th className="pr-3 py-1"></th>
              </tr>
            </thead>
            <tbody>
              {rows.map(r => {
                const d = getDraft(r);
                return (
                  <tr key={keyOf(r)} className="border-t border-gray-800/70 text-gray-300 align-top">
                    <td className="pr-3 py-1.5">
                      <div className="text-emerald-400">{r.provider}/{r.model}</div>
                      <div className="text-gray-600">{(r.capabilities || []).join(',')}</div>
                    </td>
                    <td className="pr-3 py-1.5">{r.kind}</td>
                    <td className="pr-3 py-1.5">{r.size_gb ?? (r.vram_gb != null ? `${r.vram_gb} (vram)` : '—')}</td>
                    <td className="pr-3 py-1.5">
                      <input
                        type="text"
                        value={d.quant}
                        placeholder="q4_k_m"
                        onChange={e => setDraftField(r, { quant: e.target.value })}
                        className="w-20 px-1.5 py-1 rounded bg-gray-800 border border-gray-700 text-white"
                      />
                    </td>
                    <td className="pr-3 py-1.5">
                      <div className="flex flex-wrap gap-1">
                        {MODEL_PURPOSES_ALL.map(p => (
                          <button
                            key={p}
                            type="button"
                            onClick={() => togglePurpose(r, p)}
                            className={`px-1.5 py-0.5 rounded border text-[10px] ${d.purposes.includes(p) ? 'border-violet-500/60 text-violet-300 bg-violet-500/15' : 'border-gray-700 text-gray-500 hover:border-gray-500'}`}
                          >
                            {p}
                          </button>
                        ))}
                      </div>
                    </td>
                    <td className="pr-3 py-1.5 text-gray-500">{r.last_used_at || '—'}</td>
                    <td className="pr-3 py-1.5">{r.usage_count ?? 0}</td>
                    <td className="pr-3 py-1.5 whitespace-nowrap">
                      <button type="button" onClick={() => saveRow(r)} disabled={busy}
                        className="px-2 py-1 rounded bg-violet-700/60 hover:bg-violet-600/60 text-white text-[10px] font-bold disabled:opacity-50">💾</button>
                      <button type="button" onClick={() => removeRow(r)} disabled={busy}
                        className="ml-1 px-2 py-1 rounded bg-gray-800 hover:bg-red-900/60 border border-gray-700 text-gray-300 text-[10px] disabled:opacity-50">✕</button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// lane28 MODEL-MGMT (issue #158, §9.1): R-095 Local Model Manager — GGUF download (huggingface_hub) с прогрессом/отменой,
// кэш, delete, импорт в Ollama. Скачивание — только по явному действию (mutating POST + origin-guard SEC-01);
// HF-токен — только в запросе, не сохраняется и не логируется (SEC-02).
function ManagerPanel() {
  const [view, setView] = useState<ManagerView | null>(null);
  const [repo, setRepo] = useState('Qwen/Qwen2.5-Coder-7B-Instruct-GGUF');
  const [filename, setFilename] = useState('qwen2.5-coder-7b-instruct-q4_k_m.gguf');
  const [token, setToken] = useState('');
  const [revision, setRevision] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/models/manager');
      const j = await r.json();
      if (j?.success) setView(j as ManagerView);
    } catch { /* нет данных */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.modelsPollSec * 1000);

  const post = async (path: string, body: Record<string, unknown>) => {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    return { status: r.status, json: await r.json() };
  };

  const download = async () => {
    setBusy(true);
    setMsg('');
    try {
      const { json } = await post('/api/models/manager/download', {
        repo_id: repo.trim(), filename: filename.trim() || undefined,
        revision: revision.trim() || undefined, token: token || undefined,
      });
      setMsg(json?.success ? `⬇ job ${json.job?.id} запущен` : '⚠ ' + (json?.error || 'failed'));
      setToken('');
      await load();
    } catch (e: any) {
      setMsg('⚠ ' + String(e?.message || e));
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 6000);
    }
  };

  const cancelJob = async (job: ManagerJob) => {
    await callWithConfirmation(async (tok) => {
      const r = await post('/api/models/manager/cancel', { job_id: job.id, confirmation_token: tok || undefined });
      return r.json;
    }, `Отменить job ${job.id}?`);
    await load();
  };

  const deleteFile = async (f: ManagerView['cache']['files'][number]) => {
    setBusy(true);
    try {
      const { json } = await callWithConfirmation(async (tok) => {
        const r = await post('/api/models/manager/delete', { repo_id: f.repo_id, filename: f.filename, confirmation_token: tok || undefined });
        return r.json ? { ...r.json, status: r.status } : { success: false };
      }, `Удалить ${f.repo_id}/${f.filename} из кэша?`);
      setMsg(json?.success ? `🗑 ${f.repo_id}/${f.filename} удалён` : '⚠ ' + (json?.error || 'failed'));
      await load();
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 6000);
    }
  };

  const importOllama = async (f: ManagerView['cache']['files'][number]) => {
    setBusy(true);
    try {
      const name = f.filename.replace(/\.gguf$/i, '').toLowerCase().replace(/[^a-z0-9_.-]/g, '-');
      const { json } = await post('/api/models/manager/import-ollama', { name, repo_id: f.repo_id, filename: f.filename });
      setMsg(json?.success ? `📥 импорт в Ollama как «${name}» — job ${json.job?.id}` : '⚠ ' + (json?.error || 'failed'));
      await load();
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 6000);
    }
  };

  const statusColor = (s: string) =>
    s === 'done' ? 'text-emerald-400' : s === 'error' ? 'text-red-400' : s === 'cancelled' || s === 'interrupted' ? 'text-amber-400' : 'text-cyan-300';

  return (
    <div className="rounded-xl border border-emerald-700/50 bg-gray-900/50 p-6 space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-bold">📦 Local Model Manager (R-095, GGUF)</h3>
        <button type="button" onClick={load} disabled={busy}
          className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-200 disabled:opacity-50">
          ⟳ Обновить
        </button>
      </div>
      <div className="grid md:grid-cols-2 gap-2">
        <input value={repo} onChange={e => setRepo(e.target.value)} placeholder="org/repo (HF)"
          className="px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <input value={filename} onChange={e => setFilename(e.target.value)} placeholder="файл.gguf (пусто = первый *.gguf)"
          className="px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <input value={revision} onChange={e => setRevision(e.target.value)} placeholder="revision (пусто = main)"
          className="px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <input type="password" value={token} onChange={e => setToken(e.target.value)} placeholder="HF token (опц., не логируется)"
          className="px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" autoComplete="off" />
      </div>
      <div className="flex items-center gap-2">
        <button type="button" onClick={download} disabled={busy || !repo.trim()}
          className="px-4 py-2 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50">
          ⬇ Скачать GGUF
        </button>
        {msg && <span className="text-[11px] text-cyan-300 font-mono">{msg}</span>}
      </div>
      {view && view.stats && (
        <p className="text-[11px] text-gray-500 font-mono">
          кэш: {view.stats.files} файлов · {view.stats.cache_gb} GB · jobs: {view.stats.jobs}
          {view.stats.load_error && <span className="text-red-400"> · load_error: {view.stats.load_error}</span>}
        </p>
      )}
      {view && view.jobs.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-gray-500 text-left">
                <th className="pr-3 py-1">job</th><th className="pr-3 py-1">kind</th><th className="pr-3 py-1">цель</th>
                <th className="pr-3 py-1">прогресс</th><th className="pr-3 py-1">status</th><th className="pr-3 py-1"></th>
              </tr>
            </thead>
            <tbody>
              {view.jobs.slice(0, 12).map(j => (
                <tr key={j.id} className="border-t border-gray-800/70 text-gray-300">
                  <td className="pr-3 py-1.5">{j.id}</td>
                  <td className="pr-3 py-1.5">{j.kind}</td>
                  <td className="pr-3 py-1.5 max-w-[220px] truncate">{j.name || (j.repo_id && j.filename ? `${j.repo_id}/${j.filename}` : j.repo_id)}</td>
                  <td className="pr-3 py-1.5 w-40">
                    <div className="h-1.5 rounded bg-gray-800 overflow-hidden">
                      <div className="h-full bg-emerald-500/70" style={{ width: `${Math.round((j.progress || 0) * 100)}%` }} />
                    </div>
                    <span className="text-gray-500">{j.bytes_done}/{j.bytes_total ?? '?'} B</span>
                  </td>
                  <td className={`pr-3 py-1.5 ${statusColor(j.status)}`}>{j.status}{j.error ? ` — ${j.error}` : ''}</td>
                  <td className="pr-3 py-1.5">
                    {(j.status === 'queued' || j.status === 'downloading') && (
                      <button type="button" onClick={() => cancelJob(j)}
                        className="px-2 py-1 rounded bg-gray-800 hover:bg-amber-900/60 border border-gray-700 text-gray-300 text-[10px]">✕ cancel</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {view && view.cache.files.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-gray-500 text-left">
                <th className="pr-3 py-1">файл</th><th className="pr-3 py-1">GB</th><th className="pr-3 py-1">sha256</th><th className="pr-3 py-1"></th>
              </tr>
            </thead>
            <tbody>
              {view.cache.files.map(f => (
                <tr key={`${f.repo_id}/${f.filename}`} className="border-t border-gray-800/70 text-gray-300">
                  <td className="pr-3 py-1.5 max-w-[260px] truncate text-emerald-400">{f.repo_id}/{f.filename}</td>
                  <td className="pr-3 py-1.5">{f.size_gb}</td>
                  <td className="pr-3 py-1.5 text-gray-500">{f.sha256?.slice(0, 12)}</td>
                  <td className="pr-3 py-1.5 whitespace-nowrap">
                    <button type="button" onClick={() => importOllama(f)} disabled={busy}
                      className="px-2 py-1 rounded bg-cyan-900/60 hover:bg-cyan-800/60 text-cyan-300 text-[10px] font-bold disabled:opacity-50">📥 ollama</button>
                    <button type="button" onClick={() => deleteFile(f)} disabled={busy}
                      className="ml-1 px-2 py-1 rounded bg-gray-800 hover:bg-red-900/60 border border-gray-700 text-gray-300 text-[10px] disabled:opacity-50">✕</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// lane28 R-097: бенчмарки tok/s + TTFT на детерминированных fixtures (data/models/bench/fixtures.json) против локальных серверов; история — /api/models/bench.
function BenchPanel() {
  const [bench, setBench] = useState<BenchView | null>(null);
  const [provider, setProvider] = useState('ollama');
  const [model, setModel] = useState('');
  const [fixtureId, setFixtureId] = useState('smoke');
  const [running, setRunning] = useState(false);
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/models/bench');
      const j = await r.json();
      if (j?.success) setBench(j as BenchView);
    } catch { /* нет данных */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.modelsPollSec * 1000);

  const run = async () => {
    setRunning(true);
    setMsg('');
    try {
      const r = await fetch('/api/models/bench/run', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider, model: model.trim(), fixture_id: fixtureId }),
      });
      const j = await r.json();
      const e = j?.entry as BenchHistoryEntry | undefined;
      setMsg(j?.success
        ? `⚡ ${e?.provider}/${e?.model}: TTFT ${e?.ttft_sec}s · ${e?.tps} tok/s · ${e?.tokens} tok`
        : '⚠ ' + (e?.error || j?.error || 'bench failed'));
      await load();
    } catch (e: any) {
      setMsg('⚠ ' + String(e?.message || e));
    } finally {
      setRunning(false);
      setTimeout(() => setMsg(''), 8000);
    }
  };

  return (
    <div className="rounded-xl border border-amber-700/50 bg-gray-900/50 p-6 space-y-3">
      <h3 className="text-lg font-bold">⚡ Бенчмарки локальных моделей (R-097)</h3>
      <div className="flex flex-wrap gap-2 items-center">
        <select value={provider} onChange={e => setProvider(e.target.value)}
          className="px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono">
          {['ollama', 'lmstudio', 'bionic', 'strata'].map(p => <option key={p} value={p}>{p}</option>)}
        </select>
        <input value={model} onChange={e => setModel(e.target.value)} placeholder="модель (напр. qwen2.5-coder:7b)"
          className="flex-1 min-w-[180px] px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <select value={fixtureId} onChange={e => setFixtureId(e.target.value)}
          className="px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs">
          {(bench?.fixtures || []).map(f => <option key={f.id} value={f.id}>{f.label}</option>)}
        </select>
        <button type="button" onClick={run} disabled={running || !model.trim()}
          className="px-4 py-2 rounded-lg text-xs font-bold bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-50">
          {running ? '⏳ …' : '▶ Запустить бенч'}
        </button>
        {msg && <span className="text-[11px] text-amber-300 font-mono">{msg}</span>}
      </div>
      {bench && bench.history.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-gray-500 text-left">
                <th className="pr-3 py-1">ts</th><th className="pr-3 py-1">модель</th><th className="pr-3 py-1">fixture</th>
                <th className="pr-3 py-1">TTFT</th><th className="pr-3 py-1">tok/s</th><th className="pr-3 py-1">tokens</th><th className="pr-3 py-1">ok</th>
              </tr>
            </thead>
            <tbody>
              {bench.history.slice(0, 15).map((h, i) => (
                <tr key={`${h.ts}-${i}`} className="border-t border-gray-800/70 text-gray-300">
                  <td className="pr-3 py-1 text-gray-500">{h.ts}</td>
                  <td className="pr-3 py-1 text-emerald-400">{h.provider}/{h.model}</td>
                  <td className="pr-3 py-1">{h.fixture_id}</td>
                  <td className="pr-3 py-1 text-cyan-300">{h.ttft_sec ?? '—'}s</td>
                  <td className="pr-3 py-1 text-amber-300">{h.tps ?? '—'}</td>
                  <td className="pr-3 py-1">{h.tokens}</td>
                  <td className={`pr-3 py-1 ${h.ok ? 'text-emerald-400' : 'text-red-400'}`}>{h.ok ? '✓' : `✗ ${h.error.slice(0, 40)}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// lane28 R-098: VRAM offload-advisor — автоподбор n_gpu_layers под свободную VRAM и размер модели/контекст (перед запуском).
// «unsupported ≠ 0» (OBS-01): без nvidia-smi — fail-open n_gpu_layers=-1.
function AdvisorPanel() {
  const [ov, setOv] = useState<AdvisorOverview | null>(null);
  const [rec, setRec] = useState<AdvisorRecommendation | null>(null);
  const [sizeGb, setSizeGb] = useState('4.7');
  const [paramsB, setParamsB] = useState('');
  const [quant, setQuant] = useState('Q4_K_M');
  const [ctx, setCtx] = useState('8192');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/models/advisor');
      const j = await r.json();
      if (j?.success) setOv(j as AdvisorOverview);
    } catch { /* нет данных */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.modelsPollSec * 1000);

  const recommend = async () => {
    setBusy(true);
    try {
      const r = await fetch('/api/models/advisor/recommend', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          size_gb: sizeGb ? Number(sizeGb) : undefined,
          params_b: paramsB.trim() || undefined,
          quant: quant.trim() || undefined,
          context_tokens: Number(ctx) || 8192,
        }),
      });
      const j = await r.json();
      if (j?.success) setRec(j.recommendation as AdvisorRecommendation);
    } finally {
      setBusy(false);
    }
  };

  const modeBadge = (m: string) =>
    m === 'full' ? 'bg-emerald-900/60 text-emerald-300 border-emerald-700/60'
      : m === 'partial' ? 'bg-amber-900/60 text-amber-300 border-amber-700/60'
        : m === 'cpu' ? 'bg-red-900/60 text-red-300 border-red-700/60'
          : 'bg-gray-800 text-gray-400 border-gray-700';

  return (
    <div className="rounded-xl border border-sky-700/50 bg-gray-900/50 p-6 space-y-3">
      <h3 className="text-lg font-bold">🧠 VRAM offload-advisor (R-098)</h3>
      {ov && (
        <div className="space-y-1">
          {ov.vram.supported ? (
            <>
              <div className="flex justify-between text-xs font-mono text-gray-300">
                <span>VRAM: {ov.vram.used_gb} / {ov.vram.total_gb} GB</span>
                <span className="text-emerald-400">free {ov.vram.free_gb} GB · claims {ov.claims_gb} GB · reserve {ov.reserve_gb} GB</span>
              </div>
              <div className="h-2 rounded bg-gray-800 overflow-hidden">
                <div className="h-full bg-sky-500/70"
                  style={{ width: `${Math.min(100, Math.round(((ov.vram.used_gb || 0) / (ov.vram.total_gb || 1)) * 100))}%` }} />
              </div>
            </>
          ) : (
            <p className="text-xs text-gray-500 font-mono">VRAM недоступен (unsupported ≠ 0, OBS-01) — advisor fail-open: n_gpu_layers=-1</p>
          )}
        </div>
      )}
      <div className="flex flex-wrap gap-2 items-center">
        <input value={sizeGb} onChange={e => setSizeGb(e.target.value)} placeholder="size GB"
          className="w-24 px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <input value={paramsB} onChange={e => setParamsB(e.target.value)} placeholder="params (7b)"
          className="w-24 px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <input value={quant} onChange={e => setQuant(e.target.value)} placeholder="quant (Q4_K_M)"
          className="w-28 px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <input value={ctx} onChange={e => setCtx(e.target.value)} placeholder="ctx tokens"
          className="w-28 px-3 py-2 rounded-lg bg-gray-800 border border-gray-700 text-white text-xs font-mono" />
        <button type="button" onClick={recommend} disabled={busy}
          className="px-4 py-2 rounded-lg text-xs font-bold bg-sky-600 hover:bg-sky-500 text-white disabled:opacity-50">
          {busy ? '⏳ …' : '🧠 Рекомендовать n_gpu_layers'}
        </button>
      </div>
      {rec && (
        <div className="rounded-lg border border-gray-700 bg-gray-800/50 p-3 space-y-1 text-xs font-mono">
          <div className="flex items-center gap-2">
            <span className={`px-2 py-0.5 rounded border text-[10px] font-bold ${modeBadge(rec.mode)}`}>{rec.mode}</span>
            <span className="text-gray-200">n_gpu_layers = <b className="text-sky-300">{rec.n_gpu_layers}</b>{rec.max_layers ? ` / ${rec.max_layers}` : ''}</span>
            {rec.launch && <span className="text-gray-500">launch: n_gpu_layers={rec.launch.n_gpu_layers}, n_ctx={rec.launch.n_ctx}</span>}
          </div>
          <p className="text-gray-400">
            est VRAM {rec.est_vram_gb ?? '—'} GB · budget {rec.budget_gb ?? '—'} GB · weights {rec.model.weights_gb ?? '—'} GB
            · KV {rec.model.kv_gb ?? '—'} GB @ {rec.model.context_tokens} tok
            {rec.model.layers ? ` · layers ${rec.model.layers} × hidden ${rec.model.hidden}` : ''}
          </p>
          <p className="text-gray-500">{rec.reason}</p>
        </div>
      )}
    </div>
  );
}
