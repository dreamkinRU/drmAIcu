import { session } from '../utils/storage';
import { Agent, AgentPipeline, CleanupV2ApplyResult, CleanupV2ScanResult, LogEntry, MDFile, OllamaModel, PatchInfo, ProjectFile, ProjectStats, ScreenFixBackendsResult, UpdateVersions, MemoryExportResponse, MemoryForgetResponse, MemoryImportResponse, MemoryProfileWriteResponse, MemoryProfilesResponse, PrConflictsResult, PrFileResolution, ResolvePrResult, ProvidersAvailability } from '../types';

// ============================================================================
// Агенты
// ============================================================================

export async function loadAgentsApi(): Promise<Agent[] | null> {
  try {
    const res = await fetch('/api/agents');
    if (!res.ok) return null;
    const data = await res.json();
    return data.success && Array.isArray(data.agents) ? data.agents : null;
  } catch {
    return null;
  }
}

export interface AppVersionInfo {
  version: string | null;
  lastPr: number | null;
}

export interface WaveStage {
  id: number;
  name: string;
  status: 'done' | 'doing' | 'pending';
}

export interface WaveInfo {
  wave: string;
  branch: string;
  pr: number | null;
  stages: WaveStage[];
  progress: { done: number; total: number };
}

export async function loadWavesApi(): Promise<WaveInfo[]> {
  try {
    const res = await fetch('/api/system/waves');
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data.waves) ? data.waves : [];
  } catch {
    return [];
  }
}

export interface RunMetric {
  mode: string;
  provider: string;
  model: string;
  elapsed_sec: number;
  ttft_sec: number;
  tokens: number;
  tps: number;
  provenance: Record<string, unknown>;
}

export async function loadRunsApi(limit = 5): Promise<RunMetric[]> {
  try {
    const res = await fetch(`/api/agents/runs?limit=${limit}`);
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data.runs) ? data.runs : [];
  } catch {
    return [];
  }
}

export async function loadRunActiveApi(): Promise<boolean> {
  try {
    const res = await fetch('/api/agents/run/active');
    if (!res.ok) return false;
    const data = await res.json();
    return data.active === true;
  } catch {
    return false;
  }
}

export interface CancelRunResponse {
  success: boolean;
  code?: string;
  cancelled?: boolean;
  confirmation_id?: string;
  error?: string;
}

export async function cancelRunApi(confirmationToken?: string): Promise<CancelRunResponse | null> {
  try {
    const res = await fetch('/api/agents/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_token: confirmationToken || undefined }),
    });
    const data = await res.json().catch(() => ({}));
    return { success: res.ok && data.success === true, ...data };
  } catch {
    return null;
  }
}

export async function loadAppVersionApi(): Promise<AppVersionInfo> {
  try {
    const res = await fetch('/api/version');
    if (!res.ok) return { version: null, lastPr: null };
    const data = await res.json();
    const version = typeof data.version === 'string' && data.version ? data.version : null;
    const lastPr = typeof data.last_pr === 'number' ? data.last_pr : null;
    return { version, lastPr };
  } catch {
    return { version: null, lastPr: null };
  }
}

export async function saveAgentsApi(agents: Agent[]): Promise<boolean> {
  try {
    const res = await fetch('/api/agents', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ agents }),
    });
    const data = await res.json();
    return Boolean(data.success);
  } catch {
    return false;
  }
}

export interface CouncilAgentResult {
  name: string;
  provider: string;
  model: string;
  elapsed_sec: number;
  content: string | null;
  error: string | null;
}

export async function runCouncilTaskStream(
  prompt: string,
  agents: Agent[],
  judge: Agent | null,
  handlers: {
    onStatus?: (msg: string) => void;
    onAgentDone?: (res: CouncilAgentResult) => void;
    onSingleWinner?: (name: string, content: string) => void;
    onJudgeChunk?: (judgeName: string, chunk: string) => void;
    onMeta?: (meta: StreamMetrics) => void;
    signal?: AbortSignal;
  }
): Promise<{ success: boolean; error?: string; aborted?: boolean }> {
  try {
    const res = await fetch('/api/task/council', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt, agents, judge }),
      signal: handlers.signal,
    });
    if (!res.ok || !res.body) {
      return { success: false, error: `HTTP ${res.status}` };
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const rawEvent of events) {
        const line = rawEvent.trim();
        if (!line.startsWith('data:')) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        try {
          const ev = JSON.parse(jsonStr);
          if (ev.type === 'status' && handlers.onStatus) {
            handlers.onStatus(ev.content || '');
          } else if (ev.type === 'agent_done' && handlers.onAgentDone) {
            handlers.onAgentDone(ev as CouncilAgentResult);
          } else if (ev.type === 'single_winner' && handlers.onSingleWinner) {
            handlers.onSingleWinner(ev.name || 'Agent', ev.content || '');
          } else if (ev.type === 'judge_chunk' && handlers.onJudgeChunk) {
            handlers.onJudgeChunk(ev.judge_name || 'Judge', ev.content || '');
          } else if (ev.type === 'meta' && handlers.onMeta) {
            handlers.onMeta(ev as StreamMetrics);
          } else if (ev.type === 'error') {
            return { success: false, error: ev.error || 'Ошибка консилиума' };
          }
        } catch {}
      }
    }
    return { success: true };
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      return { success: false, aborted: true };
    }
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function loadPipelinesApi(): Promise<AgentPipeline[] | null> {
  try {
    const res = await fetch('/api/pipelines');
    if (!res.ok) return null;
    const data = await res.json();
    return data.success && Array.isArray(data.pipelines) ? data.pipelines : null;
  } catch {
    return null;
  }
}

export async function savePipelinesApi(pipelines: AgentPipeline[]): Promise<boolean> {
  try {
    const res = await fetch('/api/pipelines', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pipelines }),
    });
    const data = await res.json();
    return Boolean(data.success);
  } catch {
    return false;
  }
}

export interface PipelineStepPayload {
  name: string;
  provider: string;
  model: string;
  systemPrompt: string;
  instruction?: string;
}

export async function runPipelineTaskStream(
  prompt: string,
  steps: PipelineStepPayload[],
  handlers: {
    onStepStart?: (info: { step: number; total: number; name: string; provider: string; model: string }) => void;
    onStepChunk?: (step: number, chunk: string) => void;
    onStepDone?: (info: { step: number; total: number; name: string; elapsed_sec: number }) => void;
    onMeta?: (meta: StreamMetrics) => void;
    signal?: AbortSignal;
  }
): Promise<{ success: boolean; error?: string; aborted?: boolean }> {
  try {
    const res = await fetch('/api/task/pipeline', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt, steps }),
      signal: handlers.signal,
    });
    if (!res.ok || !res.body) {
      return { success: false, error: `HTTP ${res.status}` };
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const rawEvent of events) {
        const line = rawEvent.trim();
        if (!line.startsWith('data:')) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        try {
          const ev = JSON.parse(jsonStr);
          if (ev.type === 'step_start' && handlers.onStepStart) {
            handlers.onStepStart(ev);
          } else if (ev.type === 'step_chunk' && handlers.onStepChunk) {
            handlers.onStepChunk(ev.step || 1, ev.content || '');
          } else if (ev.type === 'step_done' && handlers.onStepDone) {
            handlers.onStepDone(ev);
          } else if (ev.type === 'meta' && handlers.onMeta) {
            handlers.onMeta(ev as StreamMetrics);
          } else if (ev.type === 'error') {
            return { success: false, error: ev.error || 'Ошибка цепочки' };
          }
        } catch {}
      }
    }
    return { success: true };
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      return { success: false, aborted: true };
    }
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function buildAgentContextApi(payload: {
  files: string[];
  include_logs?: boolean;
  code_issues?: any[];
}): Promise<{ success: boolean; context_text: string; attached_files: string[]; error?: string }> {
  try {
    const res = await fetch('/api/context/build', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return { success: false, context_text: '', attached_files: [], error: `HTTP ${res.status}` };
    return await res.json();
  } catch {
    return { success: false, context_text: '', attached_files: [], error: 'Ошибка сети' };
  }
}

export async function savePatchFromConsoleApi(rawText: string): Promise<{
  success: boolean;
  filename?: string;
  patch_id?: string;
  preview?: any;
  error?: string;
}> {
  try {
    const res = await fetch('/api/patches/save-from-console', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ raw_text: rawText }),
    });
    if (!res.ok) return { success: false, error: `HTTP ${res.status}` };
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

// ============================================================================
// Ollama
// ============================================================================

export interface OllamaStatus {
  online: boolean;
  models: string[];
  processes: Array<{ name: string; size: number; vram: number }>;
}

export async function checkOllama(ollamaUrl: string): Promise<OllamaStatus> {
  const offline: OllamaStatus = { online: false, models: [], processes: [] };
  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 3000);
    const res = await fetch(`${ollamaUrl}/api/tags`, { signal: controller.signal });
    clearTimeout(timeout);
    if (!res.ok) return offline;

    const data = await res.json();
    const models: string[] = data.models?.map((m: any) => m.name) || [];

    let processes: Array<{ name: string; size: number; vram: number }> = [];
    try {
      const psRes = await fetch(`${ollamaUrl}/api/ps`);
      if (psRes.ok) {
        const psData = await psRes.json();
        processes = (psData.models || []).map((m: any) => ({
          name: m.name || m.model || 'unknown',
          size: Math.round((m.size || 0) / 1024 / 1024),
          vram: Math.round((m.size_vram || 0) / 1024 / 1024),
        }));
      }
    } catch {
      // /api/ps может быть недоступен на старых версиях Ollama
    }

    return { online: true, models, processes };
  } catch {
    return offline;
  }
}

export async function loadBionicModels(bionicUrl?: string): Promise<OllamaModel[]> {
  try {
    const q = bionicUrl ? `?url=${encodeURIComponent(bionicUrl)}` : '';
    const res = await fetch(`/api/bionic/models${q}`);
    const data = await res.json();
    return data.success ? data.models : [];
  } catch {
    return [];
  }
}

export async function loadLmStudioModels(lmstudioUrl?: string): Promise<OllamaModel[]> {
  try {
    const q = lmstudioUrl ? `?url=${encodeURIComponent(lmstudioUrl)}` : '';
    const res = await fetch(`/api/lmstudio/models${q}`);
    const data = await res.json();
    return data.success ? data.models : [];
  } catch {
    return [];
  }
}

export async function loadStrataModels(strataUrl?: string): Promise<OllamaModel[]> {
  try {
    const q = strataUrl ? `?url=${encodeURIComponent(strataUrl)}` : '';
    const res = await fetch(`/api/strata/models${q}`);
    const data = await res.json();
    return data.success ? data.models : [];
  } catch {
    return [];
  }
}

export async function loadInstalledModels(): Promise<OllamaModel[]> {
  try {
    const res = await fetch('/api/ollama/models');
    const data = await res.json();
    return data.success ? data.models : [];
  } catch {
    return [];
  }
}

export async function pullModel(name: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/ollama/pull', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

// ============================================================================
// Задачи ИИ и логи
// ============================================================================

export interface StreamMetrics {
  provider: string;
  model: string;
  elapsed_sec: number;
  ttft_sec: number;
  tokens: number;
  tps: number;
}

export async function runAiTask(prompt: string, mode: string, model?: string): Promise<{ success: boolean; result?: string; error?: string }> {
  try {
    const res = await fetch('/api/task', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt, mode, model: model || '' }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function runAiTaskStream(
  prompt: string,
  provider: string,
  model: string,
  handlers: {
    onChunk: (chunk: string) => void;
    onMeta?: (meta: StreamMetrics) => void;
    signal?: AbortSignal;
    systemPrompt?: string;
  }
): Promise<{ success: boolean; error?: string; aborted?: boolean }> {
  try {
    const res = await fetch('/api/task/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt,
        mode: 'fast',
        provider,
        model: model || '',
        system_prompt: handlers.systemPrompt || '',
      }),
      signal: handlers.signal,
    });
    if (!res.ok || !res.body) {
      return { success: false, error: `HTTP ${res.status}` };
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const rawEvent of events) {
        const line = rawEvent.trim();
        if (!line.startsWith('data:')) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        try {
          const ev = JSON.parse(jsonStr);
          if (ev.type === 'chunk' && ev.content) {
            handlers.onChunk(ev.content);
          } else if (ev.type === 'meta' && handlers.onMeta) {
            handlers.onMeta(ev as StreamMetrics);
          } else if (ev.type === 'error') {
            return { success: false, error: ev.error || 'Ошибка генерации' };
          }
        } catch {
          // игнорируем неполный JSON-фрагмент
        }
      }
    }
    return { success: true };
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      return { success: false, aborted: true };
    }
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function fetchBackendLogs(): Promise<LogEntry[]> {
  try {
    const { getPrefs } = await import('../utils/prefs');
    const res = await fetch('/api/logs?lines=' + getPrefs().logsTailLines);
    if (!res.ok) return [];
    const data = await res.json();
    if (!data.logs) return [];
    return data.logs.map((bl: any) => ({
      time: bl.time,
      level: (bl.level === 'success' ? 'success' : bl.level === 'error' ? 'error' : bl.level === 'warn' ? 'warn' : 'info') as LogEntry['level'],
      message: bl.message,
      source: bl.source || 'Core',
    }));
  } catch {
    return [];
  }
}

/**
 * Очистить ошибки и предупреждения из журнала (кнопка «Очистить ошибки» во вкладке «Логи»):
 * DELETE /api/issues/log сходит в LOG ядра и журналы плагинов data/plugins/activity/*.jsonl,
 * предупреждающий фильтр убирает только error/warn записи — info/действия остаются честно.
 */
export async function clearBackendLogIssues(): Promise<boolean> {
  try {
    const res = await fetch('/api/logs/issues', { method: 'DELETE' });
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * Отправить событие/ошибку UI на бэкенд (POST /api/logs), чтобы она осталась
 * во вкладке «Логи» даже после перезагрузки страницы. Fire-and-forget:
 * при недоступном бэкенде запись остаётся только в памяти страницы.
 */
export async function postBackendLog(entry: LogEntry): Promise<void> {
  try {
    await fetch('/api/logs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ time: entry.time, level: entry.level, message: entry.message, source: entry.source }),
    });
  } catch { /* бэкенд недоступен — лог останется локальным */ }
}

// ============================================================================
// Документация (MD-файлы)
// ============================================================================

// R-168 (v3.19.23): динамический список всех MD-документов (корень + docs/) с бэкенда.
// Пустой массив — сигнал использовать статичный fallback (mdFiles из constants).
export async function listMdDocs(): Promise<MDFile[]> {
  try {
    const res = await fetch('/api/docs/list');
    const data: { success?: boolean; docs?: Array<{ name?: unknown; title?: unknown; description?: unknown; deprecated?: unknown }> } = await res.json();
    if (!data.success || !Array.isArray(data.docs)) return [];
    return data.docs.map(d => ({
      name: String(d.name || ''),
      description: String(d.description || ''),
      title: d.title ? String(d.title) : undefined,
      deprecated: !!d.deprecated,
    })).filter(d => d.name);
  } catch {
    return [];
  }
}

export async function loadMDFile(name: string): Promise<{ content: string; error?: string }> {
  try {
    // Докам может быть вложенный путь (docs/X.md) — кодируем посегментно, иначе '/' станет %2F
    const enc = name.split('/').map(encodeURIComponent).join('/');
    const res = await fetch(`/api/md/${enc}`);
    const data = await res.json();
    if (data.error) return { content: '', error: data.error };
    return { content: data.content || '' };
  } catch {
    return { content: '', error: 'Ошибка сети' };
  }
}

export async function saveMDFile(name: string, content: string): Promise<{ success: boolean; error?: string }> {
  try {
    const enc = name.split('/').map(encodeURIComponent).join('/');
    const res = await fetch(`/api/md/${enc}` , {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

// ============================================================================
// Патчи
// ============================================================================

export interface PatchProgress {
  state: string;
  patch_id?: string;
  stage?: string;
  done?: number;
  total?: number | null;
  updated_at?: string;
}
export interface PatchReport {
  patch_id: string;
  applied_at?: string;
  files: string[];
  archive_status: string;
  archive_name?: string | null;
  backup_count: number;
}

export interface PatchStats {
  reports?: PatchReport[];
  total: number;
  applied: number;
  pending: number;
  errors: number;
  backups_count: number;
}

export async function loadPatchList(): Promise<PatchInfo[]> {
  try {
    const res = await fetch('/api/patches/list');
    const data = await res.json();
    return data.success ? data.patches : [];
  } catch {
    return [];
  }
}

export async function loadPatchStats(): Promise<PatchStats> {
  try {
    const res = await fetch('/api/patches/stats');
    const data = await res.json();
    return data.success ? data.stats : { total: 0, applied: 0, pending: 0, errors: 0, backups_count: 0 };
  } catch {
    return { total: 0, applied: 0, pending: 0, errors: 0, backups_count: 0 };
  }
}

function patchPayload(patch: PatchInfo) {
  return {
    patch_id: patch.patch_id,
    type: patch.patch_type,
    target_file: patch.target_file,
    full_file_content: patch.full_file_content || '',
    diff: patch.diff || '',
    filename: patch.filename,
  };
}

export async function previewPatch(patch: PatchInfo): Promise<any> {
  try {
    const res = await fetch('/api/patches/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patchPayload(patch)),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export interface ConfirmableResponse {
  success: boolean;
  code?: string;
  confirmation_id?: string;
  message?: string;
  error?: string;
}

/** Wave 16 (R-194): confirmation flow — 409 confirmation_required → window.confirm → повтор с single-use token. */
export async function callWithConfirmation<T extends ConfirmableResponse>(
  fn: (token?: string) => Promise<T>,
  confirmText: string,
): Promise<T> {
  let r = await fn();
  if (!r.success && r.code === 'confirmation_required' && r.confirmation_id && window.confirm(confirmText)) {
    r = await fn(r.confirmation_id);
  }
  return r;
}

export async function applyPatchApi(patch: PatchInfo, confirmationToken?: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const rawOps = (patch as any).operations;
    const isMulti = patch.patch_type === 'multi' || (Array.isArray(rawOps) && rawOps.length > 0);
    const payload = isMulti
      ? {
          patch_id: patch.patch_id,
          filename: patch.filename,
          type: 'multi',
          ...(Array.isArray(rawOps) && rawOps.length > 0 ? { operations: rawOps } : {}),
        }
      : {
          patch_id: patch.patch_id,
          filename: patch.filename,
          operations: [{
            type: patch.patch_type || (patch.diff ? 'unified_diff' : 'full_replace'),
            target_file: patch.target_file,
            full_file_content: patch.full_file_content || '',
            diff: patch.diff || '',
            find: (patch as any).find || '',
            replace: (patch as any).replace || ''
          }]
        };
    const res = await fetch('/api/patches/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...payload, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function rollbackLastPatch(confirmationToken?: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/patches/rollback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function archivePatchApi(filename: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/patches/archive', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function deletePatchApi(filename: string, confirmationToken?: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/patches/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function applyAllPendingApi(confirmationToken?: string): Promise<{ success: boolean; results: Array<{ patch_id: string; success: boolean; error?: string }> }> {
  try {
    const res = await fetch('/api/patches/apply-all', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, results: [] };
  }
}

// ============================================================================
// Система
// ============================================================================

export interface DiskUsage {
  device: string;
  mountpoint: string;
  total_gb: number;
  used_gb: number;
  free_gb: number;
  percent: number;
}

export interface NetUsage {
  recv: number;
  sent: number;
}

export interface DrmProcess {
  pid: number;
  name: string;
  port: number | null;
  uptime_seconds: number;
  cpu_percent: number | null;
  ram_mb: number | null;
}

export interface UiBuildState {
  state: 'idle' | 'building' | 'done' | string;
  started?: number | null;
  finished?: number | null;
}

export interface SystemResources {
  ram_used_gb: number;
  ram_total_gb: number;
  vram_used_gb: number;
  vram_total_gb: number;
  cpu_percent?: number | null;
  disks?: DiskUsage[];
  net?: NetUsage | null;
  uptime_seconds?: number | null;
  processes?: DrmProcess[];
  ui_build?: UiBuildState | null;
}

export async function fetchSystemResources(): Promise<SystemResources | null> {
  try {
    const res = await fetch('/api/system/resources');
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export type PushMode = 'push' | 'rebase' | 'lease';

export interface PushMainResult {
  success: boolean;
  pushed?: boolean;
  rebased?: boolean;
  force?: boolean;
  head?: string;
  count?: number;
  mode?: PushMode;
  note?: string;
  error?: string;
}

export async function pushMain(mode: PushMode = 'push'): Promise<PushMainResult | null> {
  try {
    const res = await fetch('/api/updates/push-main', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }) });
    return await res.json();
  } catch {
    return null;
  }
}

export interface MergePrResult {
  success: boolean;
  merged?: boolean;
  already_merged?: boolean;
  applied?: boolean | null;
  note?: string;
  pushed?: boolean;
  number?: number;
  head?: string;
  title?: string;
  error?: string;
  code?: string;
  frontend_rebuilt?: boolean | null;
  frontend_fingerprint?: string | null;
  frontend_build_error?: string;
  restart_required?: boolean;
  change_summary?: {
    python_changed?: boolean;
    requirements_changed?: boolean;
    npm_lock_changed?: boolean;
    frontend_changed?: boolean;
  } | null;
  postmerge_error?: string;
}

export async function mergePr(number: number): Promise<MergePrResult | null> {
  try {
    const res = await fetch('/api/updates/merge-pr', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ number }) });
    return await res.json();
  } catch {
    return null;
  }
}

export async function fetchPrConflicts(number: number): Promise<PrConflictsResult | null> {
  try {
    const res = await fetch('/api/updates/pr-conflicts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ number }) });
    return await res.json();
  } catch {
    return null;
  }
}

export async function resolvePrConflict(number: number, resolutions: PrFileResolution[], message?: string): Promise<ResolvePrResult | null> {
  try {
    const res = await fetch('/api/updates/resolve-pr', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ number, resolutions, message }) });
    return await res.json();
  } catch {
    return null;
  }
}

export interface RetestPrResult {
  success: boolean;
  number?: number;
  branch?: string;
  rerun?: number;
  runs_found?: number;
  note?: string;
  error?: string;
  code?: string;
}

export async function retestPr(number: number): Promise<RetestPrResult | null> {
  try {
    const res = await fetch('/api/updates/retest-pr', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ number }) });
    return await res.json();
  } catch {
    return null;
  }
}

export interface UpdatePrBranchResult {
  success: boolean;
  number?: number;
  branch?: string;
  rebased?: boolean;
  rerun?: number;
  runs_found?: number;
  note?: string;
  error?: string;
  code?: string;
}

export async function updatePrBranch(number: number): Promise<UpdatePrBranchResult | null> {
  try {
    const res = await fetch('/api/updates/pr-update-branch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ number }) });
    return await res.json();
  } catch {
    return null;
  }
}

export interface MicPowerState {
  success: boolean;
  supported?: boolean;
  admin?: boolean;
  muted?: boolean | null;
  device?: string | null;
  devices?: { name: string; ok: boolean }[];
  error?: string;
  code?: string;
  partial?: boolean;
  reboot_required?: boolean;
  privacy?: string | null;
}

export async function fetchMicPower(): Promise<MicPowerState | null> {
  try {
    const res = await fetch('/api/system/mic-power', { cache: 'no-store' });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function setMicPowerMuted(muted: boolean): Promise<MicPowerState | null> {
  try {
    const ac = new AbortController();
    const timer = window.setTimeout(() => ac.abort(), 20000);
    const res = await fetch('/api/system/mic-mute', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ muted }), signal: ac.signal });
    window.clearTimeout(timer);
    return await res.json();
  } catch {
    return null;
  }
}

export async function fetchMicLevel(): Promise<number | null> {
  try {
    const res = await fetch('/api/system/mic-level', { cache: 'no-store' });
    if (!res.ok) return null;
    const data = await res.json();
    return typeof data?.level === 'number' ? data.level : null;
  } catch {
    return null;
  }
}

export async function setMicLevel(level: number): Promise<boolean> {
  try {
    const res = await fetch('/api/system/mic-level', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ level: Math.max(0, Math.min(100, Math.round(level))) }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export interface UpdateVersionsPayload {
  success: boolean;
  versions?: UpdateVersions;
}

export async function fetchProvidersAvailability(): Promise<ProvidersAvailability | null> {
  try {
    const res = await fetch('/api/providers/availability', { cache: 'no-store' });
    if (!res.ok) return null;
    return (await res.json()) as ProvidersAvailability;
  } catch {
    return null;
  }
}

const VERSIONS_ETAG_KEY = 'drmUpdateVersionsEtag';

export async function fetchUpdateVersions(forcePrs = false): Promise<UpdateVersions | null> {
  try {
    const { getPrefs } = await import('../utils/prefs');
    const url = forcePrs ? '/api/updates/versions?force_prs=1' : '/api/updates/versions';
    const etag = forcePrs ? null : session.get(VERSIONS_ETAG_KEY);
    const res = await fetch(url, {
      cache: 'no-store',
      signal: AbortSignal.timeout(getPrefs().versionsFetchTimeoutSec * 1000),
      headers: etag ? { 'If-None-Match': etag } : {},
    });
    if (res.status === 304) {
      const cached = session.get(VERSIONS_ETAG_KEY + ':data');
      return cached ? (JSON.parse(cached) as UpdateVersions) : null;
    }
    if (!res.ok) return null;
    const data = (await res.json()) as UpdateVersionsPayload;
    const freshEtag = res.headers.get('ETag');
    if (data.versions && freshEtag) {
      session.set(VERSIONS_ETAG_KEY, freshEtag);
      session.set(VERSIONS_ETAG_KEY + ':data', JSON.stringify(data.versions));
    }
    return data.versions ?? null;
  } catch {
    return null;
  }
}

export interface RebuildFrontendResult {
  success: boolean;
  rebuilt?: boolean;
  frontend_stale?: boolean;
  error?: string;
  code?: string;
}

export async function rebuildFrontend(): Promise<RebuildFrontendResult | null> {
  try {
    const res = await fetch('/api/updates/rebuild-frontend', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    return await res.json();
  } catch {
    return null;
  }
}

export async function restartSystem(confirmationToken?: string): Promise<{ success: boolean; message?: string; error?: string; elevated?: boolean }> {
  try {
    const res = await fetch('/api/system/restart', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети. Система, возможно, перезапускается...' };
  }
}

export interface ElevationState {
  success: boolean;
  supported?: boolean;
  admin?: boolean;
  error?: string;
  code?: string;
}

export async function fetchElevation(): Promise<ElevationState | null> {
  try {
    const res = await fetch('/api/system/elevation', { cache: 'no-store' });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

// ============================================================================
// Проект
// ============================================================================

export async function scanProject(): Promise<{ files: ProjectFile[]; stats: ProjectStats | null }> {
  try {
    const res = await fetch('/api/project/scan');
    const data = await res.json();
    if (data.files) {
      return { files: data.files, stats: data.stats };
    }
    return { files: [], stats: null };
  } catch {
    return { files: [], stats: null };
  }
}

export async function loadProjectFile(path: string): Promise<{ success: boolean; content: string; error?: string }> {
  try {
    const res = await fetch(`/api/project/file?path=${encodeURIComponent(path)}`);
    const data = await res.json();
    if (data.success) {
      return { success: true, content: data.content };
    }
    return { success: false, content: '', error: data.error };
  } catch {
    return { success: false, content: '', error: 'Ошибка сети' };
  }
}

export async function archiveProjectFile(path: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/project/archive', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function deleteProjectFile(path: string, confirmationToken?: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/project/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function toggleImportant(path: string): Promise<{ success: boolean; important?: string[] }> {
  try {
    const res = await fetch('/api/project/important', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, action: 'toggle' }),
    });
    return await res.json();
  } catch {
    return { success: false };
  }
}

export async function bulkProjectAction(action: 'archive' | 'important' | 'delete', paths: string[]): Promise<{ success: boolean; processed: number }> {
  try {
    const res = await fetch('/api/project/bulk', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, paths }),
    });
    return await res.json();
  } catch {
    return { success: false, processed: 0 };
  }
}

export async function restoreProjectFile(archivePath: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/project/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ archive_path: archivePath }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export async function rollbackProjectAction(confirmationToken?: string): Promise<{ success: boolean; message?: string; error?: string }> {
  try {
    const res = await fetch('/api/project/rollback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmation_token: confirmationToken || undefined }) });
    return await res.json();
  } catch {
    return { success: false, error: 'Ошибка сети' };
  }
}

export interface ProjectHistoryEntry {
  action: string;
  paths: string[];
  backups: string[];
  timestamp: string;
}

export async function loadProjectHistory(): Promise<ProjectHistoryEntry[]> {
  try {
    const res = await fetch('/api/project/history');
    const data = await res.json();
    return data.history || [];
  } catch {
    return [];
  }
}

export interface ArchiveFile {
  path: string;
  filename: string;
  size: number;
  modified: string;
}

export async function loadArchiveList(): Promise<ArchiveFile[]> {
  try {
    const res = await fetch('/api/project/archive-list');
    const data = await res.json();
    return data.files || [];
  } catch {
    return [];
  }
}

// ============================================================================
// Cleanup v2 (R-165) + Screen fix-backends (R-164)
// ============================================================================

export async function cleanupV2Scan(): Promise<CleanupV2ScanResult> {
  try {
    const res = await fetch('/api/project/cleanup-v2/scan', { method: 'POST' });
    return await res.json();
  } catch {
    return { success: false, files: [], error: 'Ошибка сети' };
  }
}

export async function cleanupV2Apply(paths: string[], confirmationToken?: string): Promise<CleanupV2ApplyResult> {
  try {
    const res = await fetch('/api/project/cleanup-v2/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, processed: 0, skipped: paths, error: 'Ошибка сети' };
  }
}

export async function fixScreenBackends(): Promise<ScreenFixBackendsResult> {
  try {
    const res = await fetch('/api/screen/fix-backends', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch {
    return { success: false, installed: [], failed: [], backends: {}, still_missing: [], error: 'Ошибка сети' };
  }
}

// ============================================================================
// lane57: R-178 MEMORY-PERSONA (issue #206) — /api/memory/profiles|export|profile|import|forget
// ============================================================================

export async function fetchMemoryProfiles(sessionId?: string): Promise<MemoryProfilesResponse | null> {
  try {
    const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
    const res = await fetch(`/api/memory/profiles${qs}`);
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function exportMemoryApi(): Promise<MemoryExportResponse | null> {
  try {
    const res = await fetch('/api/memory/export');
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function saveMemoryProfile(
  body: { id?: string; name?: string; persona?: string; prefs?: Record<string, unknown>; styles?: Record<string, unknown>; set_active?: boolean },
  confirmationToken?: string,
): Promise<MemoryProfileWriteResponse> {
  try {
    const res = await fetch('/api/memory/profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'нет ответа от /api/memory/profile' };
  }
}

export async function importMemoryApi(payload: unknown, confirmationToken?: string): Promise<MemoryImportResponse> {
  try {
    const res = await fetch('/api/memory/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ payload, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'нет ответа от /api/memory/import' };
  }
}

export async function forgetMemoryApi(body: { id?: string; expired?: boolean }, confirmationToken?: string): Promise<MemoryForgetResponse> {
  try {
    const res = await fetch('/api/memory/forget', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, confirmation_token: confirmationToken || undefined }),
    });
    return await res.json();
  } catch {
    return { success: false, error: 'нет ответа от /api/memory/forget' };
  }
}

export interface OtpPendingEntry {
  action: string;
  pr?: number;
  note?: string;
  requested_at?: string;
  exp?: string;
  expired?: boolean;
  merged?: boolean;
  approved?: boolean;
}

export interface OtpPendingDiag {
  gh_available?: boolean;
  listed?: boolean;
  error?: string | null;
}

export interface OtpPendingResponse {
  success: boolean;
  pending?: OtpPendingEntry[];
  diag?: OtpPendingDiag;
}

export interface OtpPendingResult {
  entries: OtpPendingEntry[];
  diag: OtpPendingDiag | null;
}

export async function fetchOtpPending(): Promise<OtpPendingResult> {
  try {
    const res = await fetch('/api/otp/pending', { cache: 'no-store', signal: AbortSignal.timeout(15000) });
    const data = (await res.json()) as OtpPendingResponse;
    return { entries: data.success ? (data.pending || []) : [], diag: data.diag || null };
  } catch {
    return { entries: [], diag: null };
  }
}

export interface OtpIssueResult {
  success: boolean;
  otp?: string;
  action?: string;
  exp?: string;
  error?: string;
  code?: string;
}

export async function issueOtp(action: string, ttl = 15): Promise<OtpIssueResult | null> {
  try {
    const res = await fetch('/api/otp/issue', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, ttl }) });
    return await res.json();
  } catch {
    return null;
  }
}

export interface OtpApproveResult {
  success: boolean;
  approved?: boolean;
  action?: string;
  pr?: number;
  exp?: string;
  error?: string;
  code?: string;
}

export async function approveOtpAction(action: string, pr?: number): Promise<OtpApproveResult | null> {
  try {
    const res = await fetch('/api/otp/approve', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, pr }) });
    return await res.json();
  } catch {
    return null;
  }
}
