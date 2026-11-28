import { useState } from 'react';
import { OllamaModel, TabId } from '../../types';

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
    </div>
  );
}
