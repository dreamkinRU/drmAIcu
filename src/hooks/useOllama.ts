import { useState, useEffect, useRef } from 'react';
import { Provider } from '../types';
import { initialProviders } from '../utils/constants';
import { getPrefs } from '../utils/prefs';
import { usePoll } from '../utils/poll';
import { checkOllama as checkOllamaApi, loadInstalledModels as loadInstalledModelsApi, pullModel as pullModelApi } from '../services/api';
import { OllamaModel } from '../types';

export function useOllama(enabled = true) {
  const [ollamaUrl, setOllamaUrl] = useState('http://localhost:11434');
  const [providers, setProviders] = useState<Provider[]>(initialProviders);
  const [ollamaStatus, setOllamaStatus] = useState<'checking' | 'online' | 'offline'>('checking');
  const [ollamaModels, setOllamaModels] = useState<string[]>([]);
  const [ollamaProcesses, setOllamaProcesses] = useState<Array<{ name: string; size: number; vram: number }>>([]);
  const [installedModels, setInstalledModels] = useState<OllamaModel[]>([]);
  const [newModelName, setNewModelName] = useState('');
  const [isPulling, setIsPulling] = useState(false);

  // ANTI-JITTER: setState только при реальном изменении данных — иначе каждый
  // опрос создаёт новый массив и перерисовывает страницу без причины.
  const sameJson = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

  const providersRef = useRef(providers);
  providersRef.current = providers;
  const checkOllama = async () => {
    // Poll only when the Ollama provider is enabled in settings.
    if (providersRef.current.find(p => p.name === 'Ollama')?.enabled === false) return;
    const result = await checkOllamaApi(ollamaUrl);
    if (result.online) {
      setOllamaStatus(prev => (prev === 'online' ? prev : 'online'));
      setOllamaModels(prev => (sameJson(prev, result.models) ? prev : result.models));
      setOllamaProcesses(prev => (sameJson(prev, result.processes) ? prev : result.processes));
      setProviders(prev =>
        prev.map(p =>
          p.name === 'Ollama'
            ? { ...p, status: 'online', models: result.models.length }
            : p
        )
      );
    } else {
      setOllamaStatus(prev => (prev === 'offline' ? prev : 'offline'));
      setOllamaModels(prev => (prev.length === 0 ? prev : []));
      setOllamaProcesses(prev => (prev.length === 0 ? prev : []));
      setProviders(prev =>
        prev.map(p => (p.name === 'Ollama' ? { ...p, status: 'offline', models: 0 } : p))
      );
    }
  };

  const loadInstalledModels = async () => {
    const models = await loadInstalledModelsApi();
    setInstalledModels(prev => (sameJson(prev, models) ? prev : models));
  };

  const pullModel = async () => {
    if (!newModelName.trim()) return;
    setIsPulling(true);
    try {
      const data = await pullModelApi(newModelName);
      if (data.success) {
        alert(data.message);
        setNewModelName('');
        loadInstalledModels();
        checkOllama();
      } else {
        alert('Ошибка: ' + data.error);
      }
    } catch {
      alert('Ошибка сети');
    } finally {
      setIsPulling(false);
    }
  };

  useEffect(() => {
    checkOllama();
    loadInstalledModels();
  }, [ollamaUrl]);
  usePoll(() => { void checkOllama(); }, getPrefs().ollamaPollSec * 1000, enabled);
  usePoll(() => { void loadInstalledModels(); }, getPrefs().modelsPollSec * 1000, enabled);

  const totalRam = ollamaProcesses.reduce((s, m) => s + m.size, 0);
  const totalVram = ollamaProcesses.reduce((s, m) => s + m.vram, 0);

  return {
    ollamaUrl, setOllamaUrl,
    providers, setProviders,
    ollamaStatus, ollamaModels, ollamaProcesses,
    installedModels, newModelName, setNewModelName, isPulling,
    checkOllama, loadInstalledModels, pullModel,
    totalRam, totalVram,
  };
}
