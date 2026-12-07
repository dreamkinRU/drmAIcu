import { useState, useEffect, useCallback } from 'react';
import { Provider, TabId, ProvidersProfileSnapshot, LocalPolicy, ProviderQuotaAudit, ProvidersProfileSnapshotWithAudit, QuotaSummaryResponse, QuotaResetResponse, ProvidersAvailability } from '../../types';
import { t } from '../../i18n';
import { fetchProvidersAvailability } from '../../services/api';
import { usePoll } from '../../utils/poll';
import { usePrefs } from '../../utils/prefs';

interface ProvidersTabProps {
  providers: Provider[];
  providerFilter: 'all' | 'online' | 'offline';
  setProviderFilter: (filter: 'all' | 'online' | 'offline') => void;
  providerMode: 'ollama' | 'groq' | 'bionic' | 'lmstudio' | 'strata' | 'all';
  setProviderMode: (mode: 'ollama' | 'groq' | 'bionic' | 'lmstudio' | 'strata' | 'all') => void;
  selectedModel: string;
  setSelectedModel: (value: string) => void;
  installedModels: any[];
  bionicUrl?: string;
  setBionicUrl?: (url: string) => void;
  bionicModels?: any[];
  lmstudioUrl?: string;
  setLmstudioUrl?: (url: string) => void;
  lmstudioModels?: any[];
  strataUrl?: string;
  setStrataUrl?: (url: string) => void;
  strataModels?: any[];
  ollamaStatus: 'checking' | 'online' | 'offline';
  ollamaUrl: string;
  setOllamaUrl: (url: string) => void;
  ollamaProcesses: Array<{ name: string; size: number; vram: number }>;
  toggleProvider: (name: string) => void;
  setActiveTab: (tab: TabId) => void;
  installedModelsCount: number;
  newModelName?: string;
  setNewModelName?: (val: string) => void;
  isPulling?: boolean;
  pullModel?: () => void;
}

type ProviderKey = 'ollama' | 'strata' | 'lmstudio' | 'bionic' | 'groq' | 'openrouter' | 'together' | 'huggingface' | 'gemini';

interface ProviderFormState {
  host: string;
  port: string;
  apiKey: string;
  enabled: boolean;
}

interface LiveStatus {
  online: boolean;
  latency: number;
  models: string[];
  error?: string;
}

interface ModelTuning {
  num_ctx: number;
  num_predict: number;
  temperature: number;
}

const PROVIDER_DEFS: Array<{
  id: ProviderKey;
  label: string;
  legacyName: string;
  consoleMode?: 'ollama' | 'strata' | 'lmstudio' | 'bionic' | 'groq';
  defaultHost: string;
  defaultPort: string;
  suffix: string;
  isLocal: boolean;
  needsKey: boolean;
  getKeyUrl?: string;
  fallbackModels?: string[];
}> = [
  { id: 'ollama', label: 'OLLAMA', legacyName: 'Ollama', consoleMode: 'ollama', defaultHost: 'http://localhost', defaultPort: '11434', suffix: '', isLocal: true, needsKey: false },
  { id: 'strata', label: 'STRATA', legacyName: 'Strata', consoleMode: 'strata', defaultHost: 'http://127.0.0.1', defaultPort: '47831', suffix: '/v1', isLocal: true, needsKey: false },
  { id: 'lmstudio', label: 'LM Studio', legacyName: 'LM Studio', consoleMode: 'lmstudio', defaultHost: 'http://localhost', defaultPort: '1234', suffix: '/v1', isLocal: true, needsKey: false },
  { id: 'bionic', label: 'Bionic AI', legacyName: 'Bionic', consoleMode: 'bionic', defaultHost: 'http://localhost', defaultPort: '1235', suffix: '/v1', isLocal: true, needsKey: false },
  { id: 'groq', label: 'Groq', legacyName: 'Groq', consoleMode: 'groq', defaultHost: 'https://api.groq.com/openai/v1', defaultPort: '', suffix: '', isLocal: false, needsKey: true, getKeyUrl: 'https://console.groq.com/keys', fallbackModels: ['llama-3.1-8b-versatile', 'llama-3.1-70b-versatile', 'llama-3.3-70b-versatile'] },
  { id: 'openrouter', label: 'OpenRouter', legacyName: 'OpenRouter', defaultHost: 'https://openrouter.ai/api/v1', defaultPort: '', suffix: '', isLocal: false, needsKey: true, getKeyUrl: 'https://openrouter.ai/keys', fallbackModels: ['meta-llama/llama-3.1-8b-instruct:free', 'qwen/qwen-2.5-coder-32b-instruct:free'] },
  { id: 'together', label: 'Together AI', legacyName: 'Together', defaultHost: 'https://api.together.xyz/v1', defaultPort: '', suffix: '', isLocal: false, needsKey: true, getKeyUrl: 'https://api.together.xyz/settings/api-keys', fallbackModels: ['meta-llama/Llama-3.1-8B-Instruct-Turbo', 'Qwen/Qwen2.5-Coder-32B-Instruct'] },
  { id: 'huggingface', label: 'Hugging Face', legacyName: 'HuggingFace', defaultHost: 'https://api-inference.huggingface.co', defaultPort: '', suffix: '', isLocal: false, needsKey: true, getKeyUrl: 'https://huggingface.co/settings/tokens', fallbackModels: ['meta-llama/Llama-3.1-8B-Instruct', 'Qwen/Qwen2.5-Coder-32B-Instruct'] },
  { id: 'gemini', label: 'Gemini', legacyName: 'Gemini', defaultHost: 'https://generativelanguage.googleapis.com/v1beta', defaultPort: '', suffix: '', isLocal: false, needsKey: true, getKeyUrl: 'https://aistudio.google.com/app/apikey', fallbackModels: ['gemini-1.5-flash', 'gemini-2.0-flash'] },
];

function parseUrlToHostPort(rawUrl: string, defHost: string, defPort: string): { host: string; port: string } {
  if (!rawUrl) return { host: defHost, port: defPort };
  try {
    const u = new URL(rawUrl);
    const host = `${u.protocol}//${u.hostname}`;
    const port = u.port || defPort;
    return { host, port };
  } catch {
    return { host: rawUrl, port: defPort };
  }
}

function buildUrlFromParts(host: string, port: string, suffix: string): string {
  const cleanHost = host.trim().replace(/\/+$/, '');
  if (!cleanHost) return '';
  const cleanPort = port.trim();
  if (!cleanPort) return cleanHost;
  try {
    const u = new URL(cleanHost.includes('://') ? cleanHost : `http://${cleanHost}`);
    return `${u.protocol}//${u.hostname}:${cleanPort}${suffix}`;
  } catch {
    return `${cleanHost}:${cleanPort}${suffix}`;
  }
}

const STORAGE_SETTINGS_KEY = 'drmaicu_provider_settings_v2';
const MODEL_SETTINGS_KEY = 'drmaicu_model_settings_v1';

export default function ProvidersTab(props: ProvidersTabProps) {
  const {
    providers, providerMode, setProviderMode, selectedModel, setSelectedModel,
    installedModels, bionicUrl = 'http://localhost:1235/v1', setBionicUrl, bionicModels = [],
    lmstudioUrl = 'http://localhost:1234/v1', setLmstudioUrl, lmstudioModels = [],
    strataUrl = 'http://127.0.0.1:47831/v1', setStrataUrl, strataModels = [],
    ollamaStatus, ollamaUrl, setOllamaUrl, ollamaProcesses,
    toggleProvider, newModelName = '', setNewModelName, isPulling = false, pullModel,
  } = props;

  const [selectedId, setSelectedId] = useState<ProviderKey>('ollama');
  const [showKey, setShowKey] = useState(false);
  const [checkingNow, setCheckingNow] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [liveStatuses, setLiveStatuses] = useState<Record<string, LiveStatus>>({});
  const [editingModelName, setEditingModelName] = useState<string | null>(null);
  const [modelSettingsMap, setModelSettingsMap] = useState<Record<string, ModelTuning>>(() => {
    try {
      const raw = localStorage.getItem(MODEL_SETTINGS_KEY);
      if (raw) return JSON.parse(raw);
    } catch {}
    return {};
  });

  const [forms, setForms] = useState<Record<ProviderKey, ProviderFormState>>(() => {
    let saved: Partial<Record<ProviderKey, ProviderFormState>> = {};
    try {
      const raw = localStorage.getItem(STORAGE_SETTINGS_KEY);
      if (raw) saved = JSON.parse(raw);
    } catch {}

    const init = {} as Record<ProviderKey, ProviderFormState>;
    for (const def of PROVIDER_DEFS) {
      if (saved[def.id]) {
        init[def.id] = saved[def.id]!;
        continue;
      }
      let initialUrl = '';
      if (def.id === 'ollama') initialUrl = ollamaUrl;
      else if (def.id === 'strata') initialUrl = strataUrl;
      else if (def.id === 'lmstudio') initialUrl = lmstudioUrl;
      else if (def.id === 'bionic') initialUrl = bionicUrl;

      const parsed = initialUrl
        ? parseUrlToHostPort(initialUrl, def.defaultHost, def.defaultPort)
        : { host: def.defaultHost, port: def.defaultPort };

      const legacy = providers.find(p => p.name.toLowerCase() === def.legacyName.toLowerCase());
      init[def.id] = {
        host: parsed.host,
        port: parsed.port,
        apiKey: legacy?.apiKey || '',
        enabled: legacy ? Boolean(legacy.enabled) : def.isLocal,
      };
    }
    return init;
  });

  const pollStatuses = useCallback(async () => {
    const payload = PROVIDER_DEFS.filter(d => forms[d.id]?.enabled).map(d => {
      const f = forms[d.id];
      return {
        id: d.id,
        url: buildUrlFromParts(f.host, f.port, d.suffix),
        api_key: f.apiKey,
      };
    });
    if (payload.length === 0) return;
    try {
      const res = await fetch('/api/providers/ping', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ providers: payload }),
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data?.success && data.statuses) {
        setLiveStatuses(prev => ({ ...prev, ...data.statuses }));
      }
    } catch {}
  }, [forms]);

  const prefs = usePrefs();
  usePoll(() => { void pollStatuses(); }, prefs.providersPollSec * 1000);

  const activeDef = PROVIDER_DEFS.find(d => d.id === selectedId) || PROVIDER_DEFS[0];
  const activeForm = forms[selectedId];
  const activeLive = liveStatuses[selectedId];

  const updateFormField = (id: ProviderKey, patch: Partial<ProviderFormState>) => {
    setForms(prev => {
      const next = { ...prev, [id]: { ...prev[id], ...patch } };
      try {
        localStorage.setItem(STORAGE_SETTINGS_KEY, JSON.stringify(next));
      } catch {}
      return next;
    });
  };

  const handleToggleEnabled = (def: typeof PROVIDER_DEFS[number]) => {
    const nextEnabled = !forms[def.id].enabled;
    updateFormField(def.id, { enabled: nextEnabled });
    const legacy = providers.find(p => p.name.toLowerCase() === def.legacyName.toLowerCase());
    if (legacy && Boolean(legacy.enabled) !== nextEnabled) {
      toggleProvider(legacy.name);
    }
  };

  const handleCheckNow = async () => {
    setCheckingNow(true);
    await pollStatuses();
    setCheckingNow(false);
  };

  const [gwPing, setGwPing] = useState<Record<string, LiveStatus> | null>(null);
  const [gwPingBusy, setGwPingBusy] = useState(false);

  const pingViaGateway = async () => {
    const payload = PROVIDER_DEFS.filter(d => forms[d.id]?.enabled).map(d => {
      const f = forms[d.id];
      return { id: d.id, url: buildUrlFromParts(f.host, f.port, d.suffix) };
    });
    setGwPingBusy(true);
    try {
      const res = await fetch('/api/agents/capabilities/exec', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ capability: 'providers.status', params: { providers: payload } }),
      });
      const j = await res.json();
      if (j?.success && j.status === 'done') setGwPing(j.result?.statuses || {});
      else setGwPing(null);
    } catch {
      setGwPing(null);
    } finally {
      setGwPingBusy(false);
    }
  };

  const handleSaveSettings = async () => {
    try {
      localStorage.setItem(STORAGE_SETTINGS_KEY, JSON.stringify(forms));
      localStorage.setItem(MODEL_SETTINGS_KEY, JSON.stringify(modelSettingsMap));
    } catch {}

    const fullUrl = buildUrlFromParts(activeForm.host, activeForm.port, activeDef.suffix);
    if (selectedId === 'ollama' && fullUrl) setOllamaUrl(fullUrl);
    if (selectedId === 'strata' && fullUrl && setStrataUrl) setStrataUrl(fullUrl);
    if (selectedId === 'lmstudio' && fullUrl && setLmstudioUrl) setLmstudioUrl(fullUrl);
    if (selectedId === 'bionic' && fullUrl && setBionicUrl) setBionicUrl(fullUrl);

    const cfgUpdates: Record<string, any> = { model_settings: modelSettingsMap };
    for (const d of PROVIDER_DEFS) {
      const f = forms[d.id];
      const u = buildUrlFromParts(f.host, f.port, d.suffix);
      if (d.id === 'ollama') cfgUpdates.ollama_url = u;
      if (d.id === 'strata') { cfgUpdates.strata_url = u; if (f.apiKey) cfgUpdates.strata_api_key = f.apiKey; }
      if (d.id === 'lmstudio') { cfgUpdates.lmstudio_url = u; if (f.apiKey) cfgUpdates.lmstudio_api_key = f.apiKey; }
      if (d.id === 'bionic') { cfgUpdates.bionic_url = u; if (f.apiKey) cfgUpdates.bionic_api_key = f.apiKey; }
      if (d.id === 'groq') cfgUpdates.groq_api_key = f.apiKey;
      if (d.id === 'openrouter') cfgUpdates.openrouter_api_key = f.apiKey;
      if (d.id === 'together') cfgUpdates.together_api_key = f.apiKey;
      if (d.id === 'huggingface') cfgUpdates.hf_api_key = f.apiKey;
      if (d.id === 'gemini') cfgUpdates.gemini_api_key = f.apiKey;
    }

    let saveOk = false;
    let saveErrMsg = '';
    try {
      const r = await fetch('/api/providers/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ config: cfgUpdates }),
      });
      try {
        const j = r.ok ? await r.json() : null;
        if (j && j.success) {
          saveOk = true;
        } else {
          saveErrMsg = (j && j.error) || `HTTP ${r.status}`;
        }
      } catch {
        saveErrMsg = `HTTP ${r.status}`;
      }
    } catch (e: any) {
      saveErrMsg = String(e?.message || e);
    }

    if (saveOk) {
      setSaveError('');
      setSavedNotice(true);
      setTimeout(() => setSavedNotice(false), 2000);
    } else {
      setSaveError(saveErrMsg || 'Не удалось сохранить настройки');
      setTimeout(() => setSaveError(''), 5000);
    }
    await pollStatuses();
  };

  const getProviderStatusBadge = (def: typeof PROVIDER_DEFS[number]) => {
    const f = forms[def.id];
    if (!f?.enabled) {
      return { text: 'Выкл', dot: 'bg-gray-500', badge: 'bg-gray-800 border-gray-700 text-gray-400', online: false };
    }
    const live = liveStatuses[def.id];
    const isOnline = live ? live.online : def.id === 'ollama' ? ollamaStatus === 'online' : false;
    if (isOnline) {
      return {
        text: 'Онлайн',
        dot: 'bg-emerald-400 animate-pulse',
        badge: 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300',
        online: true,
      };
    }
    return {
      text: 'Оффлайн',
      dot: 'bg-red-400',
      badge: 'bg-red-500/15 border-red-500/40 text-red-300',
      online: false,
    };
  };

  const getModelsForSelected = (): Array<{ name: string; sizeLabel?: string }> => {
    if (selectedId === 'ollama') {
      if (installedModels && installedModels.length > 0) {
        return installedModels.map((m: any) => ({
          name: m.name || String(m),
          sizeLabel: m.size_gb ? `${m.size_gb} GB RAM` : undefined,
        }));
      }
      return (activeLive?.models || []).map(name => ({ name }));
    }
    if (selectedId === 'strata') {
      const list = (activeLive?.models?.length ? activeLive.models : strataModels.map((m: any) => m.name || m));
      return list.map(name => ({ name }));
    }
    if (selectedId === 'lmstudio') {
      const list = (activeLive?.models?.length ? activeLive.models : lmstudioModels.map((m: any) => m.name || m));
      return list.map(name => ({ name }));
    }
    if (selectedId === 'bionic') {
      const list = (activeLive?.models?.length ? activeLive.models : bionicModels.map((m: any) => m.name || m));
      return list.map(name => ({ name }));
    }
    const remote = activeLive?.models?.length ? activeLive.models : (activeDef.fallbackModels || []);
    return remote.map(name => ({ name }));
  };

  const modelsList = getModelsForSelected();

  // AI-02 (R-019): read-only матрица протоколов провайдеров + fallback-цепочка + TTFT-метрики запусков
  const [protocolsData, setProtocolsData] = useState<ProtocolsData | null>(null);
  const [showProtocols, setShowProtocols] = useState(false);

  const loadProtocols = useCallback(async () => {
    try {
      const res = await fetch('/api/providers/protocols?limit=10');
      const j = await res.json();
      if (j?.success) setProtocolsData(j as ProtocolsData);
    } catch {
      /* провайдеры недоступны — панель останется пустой */
    }
  }, []);

  useEffect(() => {
    if (showProtocols) loadProtocols();
  }, [showProtocols, loadProtocols]);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
      <div className="lg:col-span-5 space-y-3">
        <div className="flex items-center justify-between px-1 mb-2">
          <div className="flex items-center gap-2">
            <span className="text-lg">🌐</span>
            <h2 className="text-lg font-bold text-white">Провайдеры</h2>
          </div>
          <div className="flex items-center gap-1.5 text-xs text-gray-400">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
            <span>Автообновление: 5с</span>
          </div>
        </div>

        <div className="space-y-2.5">
          {PROVIDER_DEFS.map(def => {
            const isSelected = def.id === selectedId;
            const f = forms[def.id];
            const st = getProviderStatusBadge(def);
            return (
              <div
                key={def.id}
                onClick={() => setSelectedId(def.id)}
                className={`flex items-center justify-between px-4 py-3.5 rounded-xl border transition-all cursor-pointer ${
                  isSelected
                    ? 'border-cyan-400/80 bg-cyan-950/20 shadow-[0_0_16px_rgba(34,211,238,0.18)]'
                    : 'border-gray-800 bg-gray-900/60 hover:border-gray-700'
                } ${!f.enabled ? 'opacity-65' : ''}`}
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${st.dot}`} />
                  <span className="font-bold text-white text-sm truncate">{def.label}</span>
                </div>

                <div className="flex items-center gap-3 shrink-0" onClick={(e) => e.stopPropagation()}>
                  <span className={`px-2.5 py-0.5 rounded-md text-xs font-semibold border ${st.badge}`}>
                    {st.text}
                  </span>
                  <button
                    type="button"
                    onClick={() => handleToggleEnabled(def)}
                    className={`w-11 h-6 rounded-full transition-all relative ${f.enabled ? 'bg-cyan-500' : 'bg-gray-700'}`}
                    title={f.enabled ? 'Выключить провайдера' : 'Включить провайдера'}
                  >
                    <span
                      className="w-4 h-4 rounded-full bg-white absolute top-1 transition-all shadow"
                      style={{ left: f.enabled ? '24px' : '4px' }}
                    />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="lg:col-span-7 space-y-5">
        <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="text-base">🔌</span>
              <h3 className="text-base font-bold text-white">Подключение и статус — {activeDef.label}</h3>
            </div>
            {activeLive?.online && activeLive.latency > 0 && (
              <span className="text-xs font-mono text-emerald-400">{activeLive.latency} ms</span>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-12 gap-3">
            <div className={activeDef.isLocal ? 'sm:col-span-8' : 'sm:col-span-12'}>
              <label className="block text-xs text-gray-400 mb-1.5">Хост / URL API</label>
              <input
                type="text"
                value={activeForm.host}
                onChange={(e) => updateFormField(selectedId, { host: e.target.value })}
                placeholder={activeDef.defaultHost}
                className="w-full px-3.5 py-2.5 rounded-lg bg-gray-950/80 border border-gray-700 text-white text-sm font-mono focus:border-cyan-500 focus:outline-none"
              />
            </div>

            {activeDef.isLocal && (
              <div className="sm:col-span-4">
                <label className="block text-xs text-gray-400 mb-1.5">Порт</label>
                <input
                  type="text"
                  value={activeForm.port}
                  onChange={(e) => updateFormField(selectedId, { port: e.target.value })}
                  placeholder={activeDef.defaultPort}
                  className="w-full px-3.5 py-2.5 rounded-lg bg-gray-950/80 border border-gray-700 text-white text-sm font-mono focus:border-cyan-500 focus:outline-none"
                />
              </div>
            )}
          </div>

          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label className="text-xs text-gray-400">API-ключ {activeDef.needsKey ? '(обязателен)' : '(опционально)'}</label>
              {activeDef.getKeyUrl && (
                <a href={activeDef.getKeyUrl} target="_blank" rel="noreferrer" className="text-xs text-cyan-400 hover:underline">
                  Получить ключ →
                </a>
              )}
            </div>
            <div className="relative">
              <input
                type={showKey ? 'text' : 'password'}
                value={activeForm.apiKey}
                onChange={(e) => updateFormField(selectedId, { apiKey: e.target.value })}
                placeholder={activeDef.needsKey ? 'sk-...' : 'Не требуется для локального сервера'}
                className="w-full px-3.5 py-2.5 pr-10 rounded-lg bg-gray-950/80 border border-gray-700 text-white text-sm font-mono focus:border-cyan-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setShowKey(v => !v)}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-gray-400 hover:text-white"
                title="Показать / скрыть ключ"
              >
                {showKey ? '🙈' : '👁'}
              </button>
            </div>
          </div>

          {activeLive?.error && activeForm.enabled && !activeLive.online && (
            <div className="text-xs text-red-400 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2 font-mono">
              Ошибка подключения: {activeLive.error}
            </div>
          )}

          <div className="flex items-center justify-between pt-2 border-t border-gray-800">
            <div className="flex items-center gap-3">
              <span className="text-xs text-gray-300 font-semibold">Включен</span>
              <button
                type="button"
                onClick={() => handleToggleEnabled(activeDef)}
                className={`w-11 h-6 rounded-full transition-all relative ${activeForm.enabled ? 'bg-cyan-500' : 'bg-gray-700'}`}
              >
                <span
                  className="w-4 h-4 rounded-full bg-white absolute top-1 transition-all shadow"
                  style={{ left: activeForm.enabled ? '24px' : '4px' }}
                />
              </button>
              {savedNotice && <span className="text-xs text-emerald-400 font-semibold">✓ Сохранено</span>}
              {saveError && <span className="text-xs text-red-400 font-semibold">⚠ Ошибка сохранения: {saveError}</span>}
            </div>

            <div className="flex items-center gap-2.5">
              <button
                type="button"
                onClick={handleCheckNow}
                disabled={checkingNow}
                className="px-3.5 py-2 rounded-lg text-xs font-bold bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-200 disabled:opacity-50"
              >
                {checkingNow ? '⏳ Проверка...' : '🔍 Проверить'}
              </button>
              <button
                type="button"
                onClick={pingViaGateway}
                disabled={gwPingBusy}
                title="READ-auto capability providers.status через Capability Gateway агента (AI-01)"
                className="px-3.5 py-2 rounded-lg text-xs font-bold bg-cyan-900/60 hover:bg-cyan-800/60 border border-cyan-700/60 text-cyan-300 disabled:opacity-50"
              >
                {gwPingBusy ? '⏳ …' : '🛡 Через gateway'}
              </button>
              <button
                type="button"
                onClick={handleSaveSettings}
                className="px-4 py-2 rounded-lg text-xs font-bold bg-cyan-600 hover:bg-cyan-500 text-white shadow-lg shadow-cyan-500/20"
              >
                💾 Сохранить
              </button>
            </div>
            {gwPing && (
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(gwPing).map(([pid, st]) => (
                  <span
                    key={pid}
                    className={`px-2 py-0.5 rounded border text-[11px] font-mono ${st.online ? 'border-emerald-500/40 text-emerald-300 bg-emerald-500/10' : 'border-red-500/40 text-red-300 bg-red-500/10'}`}
                    title={st.error || `${st.models.length} моделей, ${st.latency} мс`}
                  >
                    {pid}: {st.online ? `online ${st.latency}мс` : 'offline'}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span className="text-base">🤖</span>
              <h3 className="text-base font-bold text-white">
                {activeDef.isLocal ? 'Доступные локальные модели' : 'Доступные модели'}
              </h3>
            </div>
            <span className="text-xs text-gray-400 font-mono">{modelsList.length} шт.</span>
          </div>

          {selectedId === 'ollama' && ollamaProcesses.length > 0 && (
            <div className="text-xs text-emerald-400 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-3 py-2">
              В памяти GPU/RAM: {ollamaProcesses.map(m => `${m.name} (${m.vram}MB VRAM)`).join(' • ')}
            </div>
          )}

          <div className="space-y-2 max-h-[340px] overflow-y-auto pr-1">
            {modelsList.length === 0 ? (
              <div className="text-center py-6 text-xs text-gray-500 border border-dashed border-gray-800 rounded-lg">
                Модели не обнаружены. Убедитесь, что сервер запущен и включён.
              </div>
            ) : (
              modelsList.map(m => {
                const isCurrentActive =
                  Boolean(activeDef.consoleMode) &&
                  providerMode === activeDef.consoleMode &&
                  selectedModel === m.name;
                const ms = modelSettingsMap[m.name] || { num_ctx: 8192, num_predict: 2048, temperature: 0.25 };
                const isTuning = editingModelName === m.name;
                const setM = (patch: Partial<ModelTuning>) => {
                  const updated = { ...modelSettingsMap, [m.name]: { ...ms, ...patch } };
                  setModelSettingsMap(updated);
                  try {
                    localStorage.setItem(MODEL_SETTINGS_KEY, JSON.stringify(updated));
                  } catch {}
                };
                return (
                  <div key={m.name} className="space-y-2">
                    <div
                      className={`flex items-center justify-between px-3.5 py-2.5 rounded-lg border transition-all ${
                        isCurrentActive
                          ? 'border-emerald-500/50 bg-emerald-500/10'
                          : 'border-gray-800 bg-gray-950/60 hover:border-gray-700'
                      }`}
                    >
                      <span className="font-mono text-sm text-white truncate pr-3">{m.name}</span>
                      <div className="flex items-center gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={() => setEditingModelName(isTuning ? null : m.name)}
                          className="px-2.5 py-1 rounded-md text-xs font-mono bg-gray-800 hover:bg-purple-500/20 border border-gray-700 hover:border-purple-500/50 text-purple-300"
                          title="Настройки модели: контекст, лимит токенов, температура"
                        >
                          ⚙ ctx:{ms.num_ctx}
                        </button>
                        {isCurrentActive ? (
                          <span className="px-2.5 py-1 rounded-md text-xs font-bold bg-emerald-500/20 border border-emerald-500/50 text-emerald-300">
                            Активна
                          </span>
                        ) : activeDef.consoleMode ? (
                          <button
                            type="button"
                            onClick={() => {
                              setProviderMode(activeDef.consoleMode!);
                              setSelectedModel(m.name);
                            }}
                            className="px-3 py-1 rounded-md text-xs font-semibold bg-gray-800 hover:bg-cyan-500/20 border border-gray-700 hover:border-cyan-500/50 text-gray-200"
                          >
                            Выбрать
                          </button>
                        ) : null}
                        {m.sizeLabel && (
                          <span className="text-xs font-mono text-gray-400 w-20 text-right">{m.sizeLabel}</span>
                        )}
                      </div>
                    </div>
                    {isTuning && (
                      <div className="px-3.5 py-3 rounded-lg bg-gray-900/90 border border-purple-500/30 grid grid-cols-3 gap-3 text-xs">
                        <div>
                          <label className="block text-gray-400 mb-1">Контекст (num_ctx)</label>
                          <select
                            value={ms.num_ctx}
                            onChange={(e) => setM({ num_ctx: Number(e.target.value) })}
                            className="w-full px-2 py-1.5 rounded bg-gray-800 border border-gray-700 text-white font-mono"
                          >
                            <option value={2048}>2048</option>
                            <option value={4096}>4096</option>
                            <option value={8192}>8192</option>
                            <option value={16384}>16384</option>
                            <option value={32768}>32768</option>
                          </select>
                        </div>
                        <div>
                          <label className="block text-gray-400 mb-1">Макс. токенов</label>
                          <input
                            type="number"
                            value={ms.num_predict}
                            onChange={(e) => setM({ num_predict: Number(e.target.value) || 2048 })}
                            className="w-full px-2 py-1.5 rounded bg-gray-800 border border-gray-700 text-white font-mono"
                          />
                        </div>
                        <div>
                          <label className="block text-gray-400 mb-1">Температура</label>
                          <input
                            type="number"
                            step="0.1"
                            min="0"
                            max="2"
                            value={ms.temperature}
                            onChange={(e) => setM({ temperature: parseFloat(e.target.value) || 0 })}
                            className="w-full px-2 py-1.5 rounded bg-gray-800 border border-gray-700 text-white font-mono"
                          />
                        </div>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>

          {selectedId === 'ollama' && setNewModelName && pullModel && (
            <div className="pt-3 border-t border-gray-800 flex gap-2">
              <input
                type="text"
                value={newModelName}
                onChange={(e) => setNewModelName(e.target.value)}
                placeholder="Скачать модель Ollama (например: qwen2.5-coder:7b)"
                className="flex-1 px-3 py-2 rounded-lg bg-gray-950/80 border border-gray-700 text-white text-xs font-mono focus:border-emerald-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={pullModel}
                disabled={isPulling || !newModelName.trim()}
                className="px-3.5 py-2 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                {isPulling ? '⏳ Загрузка...' : '⬇ Скачать'}
              </button>
            </div>
          )}
        </div>
      </div>
      </div>
      <LocalCorePanel />
      <ProtocolsPanel
        data={protocolsData}
        open={showProtocols}
        onToggle={() => setShowProtocols(v => !v)}
        onRefresh={loadProtocols}
      />
      <QuotaLedgerPanel />
    </div>
  );
}

// AI-02 (R-019): матрица протоколов провайдеров (read-only /api/providers/protocols)
interface ProtocolEntry {
  id: string;
  kind: string;
  protocol: string;
  streaming: string;
  auth: string;
  api_key_configured: boolean;
  base_url: string;
  health_path: string;
  timeout_sec: number;
  limits: string | null;
  enabled: boolean;
}

interface ProtocolRun {
  mode: string;
  provider: string;
  model: string;
  elapsed_sec: number;
  ttft_sec: number;
  tokens: number;
  tps: number;
  provenance?: Record<string, unknown>;
}

interface ProtocolsData {
  protocols: ProtocolEntry[];
  fallback_chain: { order: number; provider: string; model: string; name: string }[];
  runs: ProtocolRun[];
}

function ProtocolsPanel({
  data,
  open,
  onToggle,
  onRefresh,
}: {
  data: ProtocolsData | null;
  open: boolean;
  onToggle: () => void;
  onRefresh: () => void;
}) {
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50">
      <div className="flex items-center justify-between px-4 py-3">
        <button type="button" onClick={onToggle} className="flex items-center gap-2 text-sm font-bold text-white">
          <span>{open ? '▾' : '▸'}</span>
          🧭 Протоколы провайдеров · fallback-цепочка · TTFT
        </button>
        {open && (
          <button
            type="button"
            onClick={onRefresh}
            className="px-3 py-1 rounded-lg text-xs font-semibold bg-gray-800/60 border border-gray-700 text-gray-300 hover:border-gray-600"
          >
            ⟳ Обновить
          </button>
        )}
      </div>
      {open && (
        <div className="px-4 pb-4 space-y-3">
          {!data ? (
            <div className="text-xs text-gray-500">Загрузка…</div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-[11px] font-mono">
                  <thead>
                    <tr className="text-gray-500 text-left">
                      <th className="pr-3 py-1">провайдер</th>
                      <th className="pr-3 py-1">kind</th>
                      <th className="pr-3 py-1">протокол</th>
                      <th className="pr-3 py-1">stream</th>
                      <th className="pr-3 py-1">auth</th>
                      <th className="pr-3 py-1">key</th>
                      <th className="pr-3 py-1">timeout</th>
                      <th className="pr-3 py-1">base_url</th>
                      <th className="pr-3 py-1">статус</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.protocols.map(p => (
                      <tr key={p.id} className="border-t border-gray-800/70 text-gray-300">
                        <td className="pr-3 py-1 text-white">{p.id}</td>
                        <td className="pr-3 py-1">{p.kind}</td>
                        <td className="pr-3 py-1">{p.protocol}</td>
                        <td className="pr-3 py-1">{p.streaming}</td>
                        <td className="pr-3 py-1">{p.auth}</td>
                        <td className="pr-3 py-1">{p.api_key_configured ? '✓ настроен' : p.auth === 'required' ? '✗ нет' : '—'}</td>
                        <td className="pr-3 py-1">{p.timeout_sec}s</td>
                        <td className="pr-3 py-1 max-w-[220px] truncate" title={p.base_url}>{p.base_url}</td>
                        <td className={`pr-3 py-1 ${p.enabled ? 'text-emerald-400' : 'text-gray-500'}`}>
                          {p.enabled ? 'on' : 'off'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="text-[11px] text-gray-400">
                <span className="text-gray-500 font-sans font-bold">Fallback-цепочка (local-first): </span>
                <span className="font-mono">
                  {data.fallback_chain.map(c => `${c.order}.${c.provider}/${c.model}`).join(' → ')}
                </span>
              </div>
              {data.runs.length > 0 && (
                <div className="overflow-x-auto">
                  <div className="text-[11px] text-gray-500 font-sans font-bold mb-1">Последние запуски (TTFT):</div>
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr className="text-gray-500 text-left">
                        <th className="pr-3 py-1">режим</th>
                        <th className="pr-3 py-1">модель</th>
                        <th className="pr-3 py-1">TTFT</th>
                        <th className="pr-3 py-1">elapsed</th>
                        <th className="pr-3 py-1">tps</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.runs.slice(-8).reverse().map((r, i) => (
                        <tr key={i} className="border-t border-gray-800/70 text-gray-300">
                          <td className="pr-3 py-1">{r.mode}</td>
                          <td className="pr-3 py-1">{r.provider}/{r.model}</td>
                          <td className="pr-3 py-1 text-cyan-300">{r.ttft_sec}s</td>
                          <td className="pr-3 py-1">{r.elapsed_sec}s</td>
                          <td className="pr-3 py-1">{r.tps}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

// lane17 LOCAL-CORE (issue #137): R-069 единый профиль локальных провайдеров + R-070 политика ADR-09
// (local-first по умолчанию, cloud — только opt-in allow_cloud с видимой пометкой) + probe (SSRF-guard на бэке).
// lane19 QUOTA-AUDIT (issue #144): R-090 — badge аудита лимитов/ошибок провайдера (quota_exhausted|auth_failed|rate_limited|server_error|unknown).
function quotaAuditBadge(a?: ProviderQuotaAudit | null): { text: string; cls: string; title: string } | null {
  if (!a || !a.last || !a.total) return null;
  const c = a.last.class;
  const day = a.day?.total ?? 0;
  const title = `R-090: last=${c} status=${a.last.status_code ?? '—'} source=${a.last.source}` +
    (a.last.retry_after_sec != null ? ` retry-after=${a.last.retry_after_sec}s` : '') +
    ` · day total=${a.day?.total ?? 0} quota=${a.day?.quota_events ?? 0} · week total=${a.week?.total ?? 0} · ${a.last.detail || ''}`;
  if (c === 'quota_exhausted') return { text: `QUOTA ×${day}`, cls: 'border-red-500/60 text-red-300 bg-red-500/15', title };
  if (c === 'rate_limited') return { text: `RATE-LIMIT ×${day}`, cls: 'border-amber-500/60 text-amber-300 bg-amber-500/15', title };
  if (c === 'auth_failed') return { text: `AUTH ×${day}`, cls: 'border-orange-500/60 text-orange-300 bg-orange-500/15', title };
  if (c === 'server_error') return { text: `5XX ×${day}`, cls: 'border-red-500/40 text-red-200 bg-red-500/10', title };
  return { text: `ERR ×${day}`, cls: 'border-gray-600 text-gray-400 bg-gray-800/50', title };
}

function LocalCorePanel() {
  const [snap, setSnap] = useState<ProvidersProfileSnapshot | null>(null);
  const [policy, setPolicy] = useState<LocalPolicy | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [diagAll, setDiagAll] = useState(false);
  const [diagOpen, setDiagOpen] = useState<Record<string, boolean>>({});
  const [scan, setScan] = useState<any>(null);
  const [scanBusy, setScanBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const sp = await fetch('/api/providers/profiles?probe=true&timeout=1.5');
      const sr = await fetch('/api/providers/policy');
      const jp = await sp.json();
      const jr = await sr.json();
      if (jp?.success) setSnap(jp as ProvidersProfileSnapshot);
      if (jr?.success) setPolicy(jr.policy as LocalPolicy);
    } catch { /* панель остаётся пустой */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.providersPollSec * 1000);

  // R-183: остаток free-tier квоты облачных провайдеров (x-ratelimit-* headers + локальные счётчики)
  const [avail, setAvail] = useState<ProvidersAvailability | null>(null);
  const pollAvail = useCallback(async () => {
    setAvail(await fetchProvidersAvailability());
  }, []);
  usePoll(() => { void pollAvail(); }, prefs.providersPollSec * 1000);
  useEffect(() => { void pollAvail(); }, [pollAvail]);
  const availById = new Map((avail?.cloud || []).map(c => [c.id, c]));

  const postJson = async (url: string, body: unknown) => {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return { r, j: await r.json().catch(() => null) };
  };

  const toggleCloudOptIn = async () => {
    if (!policy) return;
    setBusy(true);
    setMsg('');
    try {
      const { r, j } = await postJson('/api/providers/config', { config: { allow_cloud: !policy.allow_cloud } });
      if (j?.success) {
        setMsg(!policy.allow_cloud ? '☁️ Cloud opt-in включён: облако доступно явно' : '🔒 Cloud выключен: local-first, облако — только по лимитам');
        await load();
      } else {
        setMsg('⚠ ' + (j?.error || ('HTTP ' + r.status)));
      }
    } catch (e: any) {
      setMsg('⚠ ' + String(e?.message || e));
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 6000);
    }
  };

  const probeNow = async () => {
    setBusy(true);
    setMsg('');
    try {
      const { j } = await postJson('/api/providers/probe', { timeout: 2.0 });
      setMsg(j?.success
        ? 'probe: ' + (j.results || []).map((x: any) => x.provider + '=' + (x.ok ? 'ok' : 'off')).join(', ')
        : '⚠ ' + (j?.error || 'probe failed'));
      await load();
    } catch (e: any) {
      setMsg('⚠ ' + String(e?.message || e));
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 6000);
    }
  };
  const runScan = async () => {
    if (scanBusy) return;
    setScanBusy(true);
    try {
      const r = await fetch('/api/providers/local-scan', { cache: 'no-store' });
      const j = await r.json();
      setScan(j?.success ? j : { success: false, error: j?.error || 'HTTP ' + r.status });
    } catch (e: any) {
      setScan({ success: false, error: String(e?.message || e) });
    } finally {
      setScanBusy(false);
    }
  };

  const localRows = (snap?.providers || []).filter(p => p.kind === 'local');
  const cloudRows = (snap?.providers || []).filter(p => p.kind === 'cloud');
  const ttftByProvider = new Map((snap?.ttft?.per_provider || []).map(r => [r.provider, r]));
  const snapA = snap as ProvidersProfileSnapshotWithAudit | null;
  const auditList = new Map((snapA?.quota_audit || []).map(a => [a.provider, a]));
  const auditOf = (id: string): ProviderQuotaAudit | null =>
    ((snapA?.providers || []).find(p => p.id === id)?.quota_audit) ?? auditList.get(id) ?? null;

  return (
    <div className="rounded-xl border border-emerald-800/60 bg-gray-900/50 mb-6">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <div className="flex items-center gap-2 text-sm font-bold text-white">
          <span>🧭</span>
          <span>Локальные провайдеры и политика доступа</span>
          <span className={`px-2 py-0.5 rounded border text-[11px] font-mono ${policy?.allow_cloud ? 'border-amber-500/50 text-amber-300 bg-amber-500/10' : 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10'}`}>
            {policy?.marker || 'LOCAL-FIRST'}
          </span>
          <span className="px-2 py-0.5 rounded border text-[11px] font-mono border-cyan-500/50 text-cyan-300 bg-cyan-500/10"
            title="R-090 QUOTA-AUDIT: аудит лимитов/ошибок провайдеров (429/401/402/quota/rate-limit; fail-closed: unknown != quota)">
            Аудит лимитов
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" data-testid="providers-diag-toggle" onClick={() => setDiagAll(v => !v)}
            title="Диагностические строки (endpoint/timeout/TTFT) в карточках провайдеров"
            className={`px-3 py-1.5 rounded-lg text-xs font-bold border ${diagAll ? 'bg-cyan-600/30 border-cyan-500/60 text-cyan-200 hover:bg-cyan-600/50' : 'bg-gray-800 border-gray-700 text-gray-300 hover:bg-gray-700'}`}>
            {t('providers.diagToggle')}: {diagAll ? t('providers.diagOn') : t('providers.diagOff')}
          </button>
          <button type="button" data-testid="providers-local-scan" onClick={() => void runScan()} disabled={scanBusy}
            title="Скан известных каталогов моделей на диске + проба локальных серверов"
            className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-200 disabled:opacity-50">
            {scanBusy ? '…' : `🔎 ${t('providers.scanBtn')}`}
          </button>
          <button type="button" onClick={probeNow} disabled={busy}
            className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-200 disabled:opacity-50">
            🔍 Probe локальных
          </button>
          <button type="button" onClick={toggleCloudOptIn} disabled={busy || !policy}
            title="ADR-09: облачный провайдер — только явный opt-in (allow_cloud в settings.json) с пометкой в UI/логах"
            className={`px-3 py-1.5 rounded-lg text-xs font-bold border disabled:opacity-50 ${policy?.allow_cloud ? 'bg-amber-600/30 border-amber-500/60 text-amber-200 hover:bg-amber-600/50' : 'bg-gray-800 border-gray-700 text-gray-200 hover:bg-gray-700'}`}>
            {policy?.allow_cloud ? '☁️ Cloud: OPT-IN ON' : '🔒 Cloud: OFF (opt-in)'}
          </button>
        </div>
      </div>
      {msg && <div className="px-4 pb-2 text-[11px] text-cyan-300 font-mono">{msg}</div>}
      <div className="px-4 pb-4 grid grid-cols-1 lg:grid-cols-2 gap-3">
        {localRows.map(p => {
          const ttft = ttftByProvider.get(p.id);
          const statusBadge = p.status === 'ok'
            ? 'border-emerald-500/40 text-emerald-300 bg-emerald-500/10'
            : p.status === 'degraded'
              ? 'border-amber-500/40 text-amber-300 bg-amber-500/10'
              : p.status === 'disabled'
                ? 'border-gray-600 text-gray-400 bg-gray-800/40'
                : 'border-red-500/40 text-red-300 bg-red-500/10';
          const qa = quotaAuditBadge(auditOf(p.id));
          return (
            <div key={p.id} className="rounded-lg border border-gray-800 bg-gray-950/60 p-3 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-white text-sm">{p.id}</span>
                <span className="flex items-center gap-1.5">
                  {qa && <span className={`px-2 py-0.5 rounded border text-[11px] font-mono ${qa.cls}`} title={qa.title}>{qa.text}</span>}
                  <span className={`px-2 py-0.5 rounded border text-[11px] font-mono ${statusBadge}`}>
                    {p.status}{p.online ? ' · ' + p.latency_ms + 'мс' : ''} · {p.models_count} моделей
                  </span>
                </span>
              </div>
              {diagAll || diagOpen[p.id] ? (
                <>
                <div className="text-[11px] font-mono text-gray-400 truncate" title={p.base_url}>{p.protocol} · {p.streaming} · {p.health_path} · timeout {p.timeout_sec}s · {p.base_url}</div>
                <div className="text-[11px] text-gray-500">
                  ctx: {snap?.context_limits?.[p.id]?.context_tokens ?? '—'}
                  {ttft ? ` · TTFT avg ${ttft.avg_ttft_sec ?? '—'}s · last ${ttft.last_ttft_sec ?? '—'}s · ${ttft.runs} runs` : ' · TTFT пока нет'}
                </div>
                </>
              ) : (
                <button type="button" data-testid={`provider-diag-${p.id}`} onClick={() => setDiagOpen(m => ({ ...m, [p.id]: true }))}
                  className="text-[11px] text-gray-500 hover:text-cyan-300">
                  ▸ {t('providers.diagCard')}
                </button>
              )}
              {p.degradation && p.status !== 'ok' && (
                <div className="text-[11px] text-amber-400/90 bg-amber-500/5 border border-amber-500/20 rounded px-2 py-1">{p.degradation}</div>
              )}
            </div>
          );
        })}
        {cloudRows.length > 0 && (
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3">
            <div className="font-bold text-white text-sm mb-1">☁️ Cloud (только opt-in)</div>
            <div className="flex flex-wrap gap-1.5">
              {cloudRows.map(p => {
                const qa = quotaAuditBadge(auditOf(p.id));
                const rem = availById.get(p.id)?.remaining || null;
                const quotaBadge = rem
                  ? rem.hard_stopped
                    ? { text: `QUOTA STOP · ${rem.reason || '?'}`, cls: 'border-red-500/60 text-red-300 bg-red-500/15' }
                    : { text: `↓${rem.tokens_hour != null ? rem.tokens_hour + ' tok/h' : ''}${rem.tokens_hour != null && rem.req_day != null ? ' · ' : ''}${rem.req_day != null ? rem.req_day + ' req/d' : ''}`, cls: 'border-emerald-500/40 text-emerald-300 bg-emerald-500/10' }
                  : null;
                return (
                  <span key={p.id} className="inline-flex items-center gap-1">
                    <span className={`px-2 py-0.5 rounded border text-[11px] font-mono ${p.enabled ? 'border-amber-500/40 text-amber-300 bg-amber-500/10' : 'border-gray-700 text-gray-500 bg-gray-900/60'}`}
                      title={p.degradation || p.error || ''}>
                      {p.id}: {p.enabled ? 'opt-in on' : 'off'}{p.api_key_configured ? ' · key ✓' : ' · нет key'}
                    </span>
                    {qa && <span className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${qa.cls}`} title={qa.title}>{qa.text}</span>}
                    {quotaBadge && (
                      <span data-testid={`pa-quota-${p.id}`} className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${quotaBadge.cls}`} title={t('pa.quotaTitle')}>
                        {quotaBadge.text}
                      </span>
                    )}
                  </span>
                );
              })}
            </div>
          </div>
        )}
        {snap?.resources && (
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3">
            <div className="font-bold text-white text-sm mb-1">🧠 VRAM</div>
            {snap.resources.vram.supported ? (
              <div className="text-[11px] font-mono text-gray-300">
                {snap.resources.vram.used_gb} / {snap.resources.vram.total_gb} GB занято · free {snap.resources.vram.free_gb} GB
                {snap.resources.vram_occupied_claims_gb > 0 && <> · claims {snap.resources.vram_occupied_claims_gb} GB</>}
              </div>
            ) : (
              <div className="text-[11px] font-mono text-gray-500">VRAM недоступен (unsupported ≠ 0, OBS-01) — admit fail-open</div>
            )}
            <div className="text-[11px] text-gray-500 mt-1">
              приоритеты: {Object.entries(snap.resources.consumer_priority).sort((a, b) => a[1] - b[1]).map(([k]) => k).join(' > ')}
              {snap.resources.governor && <> · ResourceGovernor: до {snap.resources.governor.max_concurrent_calls} вызовов, {snap.resources.governor.worker_count} воркеров</>}
            </div>
          </div>
        )}
      {scan && (
        <div data-testid="providers-local-scan-results" className="px-4 pb-4">
          <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3 space-y-2">
            <div className="text-xs font-bold text-gray-200">
              🔎 {t('providers.scanTitle')}: {scan.success ? `${scan.scan?.total_models ?? 0} · ~${scan.scan?.total_size_gb ?? 0} ГБ` : `⚠ ${scan.error || 'error'}`}
            </div>
            {scan.success && (
              <>
                <div className="text-[11px] text-gray-500 font-bold">{t('providers.scanServers')}:</div>
                <div className="flex flex-wrap gap-1.5">
                  {(scan.servers || []).map((s: any) => (
                    <span key={s.id} className={`px-2 py-0.5 rounded border text-[11px] font-mono ${s.online ? 'border-emerald-500/40 text-emerald-300 bg-emerald-500/10' : 'border-red-500/40 text-red-300 bg-red-500/10'}`}>
                      {s.id} {s.online ? '●' : '○'} {s.url}
                    </span>
                  ))}
                </div>
                <div className="text-[11px] text-gray-500 font-bold">{t('providers.scanDirs')}:</div>
                <div className="space-y-0.5">
                  {(scan.scan?.dirs || []).filter((d: any) => d.exists).map((d: any) => (
                    <div key={d.kind + d.path} className="text-[11px] font-mono text-gray-400 truncate" title={d.path}>
                      {d.kind} · {d.models?.length ?? 0} мод. · ~{d.size_gb} ГБ · {d.path}
                    </div>
                  ))}
                </div>
                <div className="space-y-0.5">
                  {(scan.hints || []).map((h: string, i: number) => (
                    <div key={i} className="text-[11px] text-amber-300/90">💡 {h}</div>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}
      </div>
    </div>
  );
}

// lane48 R-171 QUOTA-LEDGER (issue #197, Wave 9 §9.4): панель SQLite-леджера квот (data/quota/ledger.db).
// GET /api/quota/summary (read-only) — usage по окнам minute/day/week + day-limit hard-stop из settings.json;
// POST /api/quota/reset — mutating: origin-guard + single-use confirmation token (сначала 409 confirmation_required,
// затем повтор POST с confirmation_token). Fail-closed: status UNAVAILABLE показываем, не падаем.
function QuotaLedgerPanel() {
  const [sum, setSum] = useState<QuotaSummaryResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [ledgerOpen, setLedgerOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch('/api/quota/summary');
      const j = await r.json();
      if (j?.success) setSum(j as QuotaSummaryResponse);
    } catch { /* панель остаётся пустой */ }
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void load(); }, prefs.providersPollSec * 1000);

  const resetLedger = async () => {
    setBusy(true);
    setMsg('');
    try {
      const post = (body: unknown) => fetch('/api/quota/reset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      let r = await post({});
      let j: QuotaResetResponse | null = await r.json().catch(() => null);
      if (r.status === 409 && j?.confirmation_id) {
        r = await post({ confirmation_token: j.confirmation_id });
        j = await r.json().catch(() => null);
      }
      setMsg(j?.success
        ? `reset: удалено usage=${j.reset?.deleted_usage ?? 0}, cooldowns=${j.reset?.deleted_cooldowns ?? 0}`
        : '⚠ ' + (j?.error || j?.code || ('HTTP ' + r.status)));
      await load();
    } catch (e: any) {
      setMsg('⚠ ' + String(e?.message || e));
    } finally {
      setBusy(false);
      setTimeout(() => setMsg(''), 6000);
    }
  };

  const fmtTs = (ts?: number | null) => {
    if (!ts) return '—';
    try { return new Date(ts * 1000).toISOString().replace('T', ' ').slice(0, 19) + 'Z'; } catch { return String(ts); }
  };

  return (
    <div className="rounded-xl border border-cyan-800/60 bg-gray-900/50 mb-6">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <button type="button" data-testid="quota-ledger-toggle" onClick={() => setLedgerOpen(v => !v)}
          className="flex items-center gap-2 text-sm font-bold text-white">
          <span>{ledgerOpen ? '▾' : '▸'}</span>
          <span>🧾</span>
          <span>Журнал лимитов (SQLite data/quota/ledger.db)</span>
          <span className={`px-2 py-0.5 rounded border text-[11px] font-mono ${sum?.status === 'OK' ? 'border-emerald-500/50 text-emerald-300 bg-emerald-500/10' : 'border-red-500/60 text-red-300 bg-red-500/15'}`}
            title="GET /api/quota/summary — read-only; при corrupt БД status=UNAVAILABLE (fail-closed)">
            {sum?.status ?? '…'}
          </span>
        </button>
        <button type="button" onClick={resetLedger} disabled={busy}
          title="POST /api/quota/reset — WRITE: origin-guard + single-use confirmation token (TTL 15 мин, params-hash)"
          className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-800 hover:bg-gray-700 border border-gray-700 text-gray-200 disabled:opacity-50">
          ⟲ Сбросить ledger
        </button>
      </div>
      {msg && <div className="px-4 pb-2 text-[11px] text-cyan-300 font-mono">{msg}</div>}
      {ledgerOpen && <div className="px-4 pb-4 overflow-x-auto">
        {sum && sum.providers.length > 0 ? (
          <table className="w-full text-[11px] font-mono">
            <thead>
              <tr className="text-gray-500 text-left">
                <th className="pr-3 py-1">provider</th>
                <th className="pr-3 py-1">day tokens</th>
                <th className="pr-3 py-1">day requests</th>
                <th className="pr-3 py-1">limit</th>
                <th className="pr-3 py-1">status</th>
                <th className="pr-3 py-1">cooldown</th>
              </tr>
            </thead>
            <tbody>
              {sum.providers.map(p => (
                <tr key={p.provider} className="border-t border-gray-800/70 text-gray-300">
                  <td className="pr-3 py-1 text-white">{p.provider}</td>
                  <td className="pr-3 py-1">{p.used_tokens_day}</td>
                  <td className="pr-3 py-1">{p.used_requests_day}</td>
                  <td className="pr-3 py-1 text-gray-400">
                    {p.day_tokens_limit ?? '—'} tok / {p.day_requests_limit ?? '—'} req
                  </td>
                  <td className="pr-3 py-1">
                    {p.hard_stopped
                      ? <span className="px-1.5 py-0.5 rounded border border-red-500/60 text-red-300 bg-red-500/15">HARD-STOP {p.reason}</span>
                      : <span className="px-1.5 py-0.5 rounded border border-emerald-500/40 text-emerald-300 bg-emerald-500/10">ok</span>}
                  </td>
                  <td className="pr-3 py-1 text-amber-300/90">
                    {p.cooldown_active ? `до ${fmtTs(p.cooldown_until)}` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="text-[11px] text-gray-500 font-mono">
            {sum?.status === 'UNAVAILABLE' ? 'ledger UNAVAILABLE (corrupt БД, fail-closed) — ' + (sum.error || '') : 'нет записей usage'}
          </div>
        )}
        {sum && sum.entries.length > 0 && (
          <div className="mt-2 text-[11px] font-mono text-gray-500">
            entries: {sum.entries.map(e => {
              const day = e.windows?.day;
              return `${e.provider}/${e.model || '*'}: day=${day ? day.used_tokens + 't/' + day.used_requests + 'r' : '—'}${e.cooldown_active ? ' cooldown' : ''}`;
            }).join(' · ')}
          </div>
        )}
      </div>}
    </div>
  );
}
