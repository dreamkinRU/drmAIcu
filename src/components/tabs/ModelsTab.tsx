import { useCallback, useEffect, useState } from 'react';
import { OllamaModel, TabId, ModelPurpose, RegistryMatrixRow, ResourceView } from '../../types';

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

  useEffect(() => {
    loadRunMetrics();
    const t = setInterval(loadRunMetrics, 10000);
    return () => clearInterval(t);
  }, [loadRunMetrics]);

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

  useEffect(() => {
    load();
    const id = setInterval(load, 10000);
    return () => clearInterval(id);
  }, [load]);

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

  useEffect(() => {
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, [load]);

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
      await fetch('/api/models/registry/remove', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider: r.provider, model: r.model }),
      });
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
