import { useCallback, useEffect, useState } from 'react';
import { callWithConfirmation } from '../../services/api';
import type {
  ObsMetricsResponse,
  VibeAutoActionResponse,
  VibeAutoCycle,
  VibeAutoCyclesResponse,
  VibeAutoMetricsResponse,
  VibeAutoStartResponse,
  VibeJournalEntry,
  VibeJournalResponse,
  VibeMode,
  VibeMetricsResponse,
  VibeRun,
  VibeRunDetailResponse,
  VibeRunResponse,
  VibeRunsResponse,
  VibeStatusResponse,
  SelfCheckRunResponse,
  SelfCheckStatusResponse,
  SelfCheckVerdict,
  VibePipelineResponse,
} from '../../types';
import { usePoll } from '../../utils/poll';
import { usePrefs } from '../../utils/prefs';

type VibeCheckpoint = {
  run_id: string;
  step?: string;
  saved_at?: string;
  error?: string;
  state?: { run?: { status?: string; step?: string } };
};
type VibeRunDetail = VibeRunDetailResponse & { checkpoint?: VibeCheckpoint | null };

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

const STATUS_STYLE: Record<string, string> = {
  running: 'bg-cyan-500/10 border-cyan-500/40 text-cyan-300',
  preview_ready: 'bg-amber-500/10 border-amber-500/40 text-amber-300',
  applied: 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300',
  apply_failed: 'bg-red-500/10 border-red-500/40 text-red-300',
  failed: 'bg-red-500/10 border-red-500/40 text-red-300',
  escalated: 'bg-orange-500/10 border-orange-500/40 text-orange-300',
  cancelled: 'bg-gray-800 border-gray-700 text-gray-400',
};

const AUTO_STATUS_STYLE: Record<string, string> = {
  running: 'bg-cyan-500/10 border-cyan-500/40 text-cyan-300',
  awaiting_confirmation: 'bg-orange-500/10 border-orange-500/40 text-orange-300',
  done: 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300',
  failed: 'bg-red-500/10 border-red-500/40 text-red-300',
  killed: 'bg-gray-800 border-gray-700 text-gray-400',
  limit_reached: 'bg-amber-500/10 border-amber-500/40 text-amber-300',
};

function statusChip(status: string) {
  const cls = STATUS_STYLE[status] || 'bg-gray-800 border-gray-700 text-gray-400';
  return (
    <span className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border whitespace-nowrap ${cls}`}>
      {status}
    </span>
  );
}

function btn(extra: string) {
  return `px-2.5 py-1 rounded-md text-xs font-semibold border transition-all ${extra}`;
}

export default function VibeTab() {
  const [status, setStatus] = useState<VibeStatusResponse | null>(null);
  const [runs, setRuns] = useState<VibeRun[]>([]);
  const [journal, setJournal] = useState<VibeJournalEntry[]>([]);
  const [metrics, setMetrics] = useState<VibeMetricsResponse | null>(null);
  const [obsMetrics, setObsMetrics] = useState<ObsMetricsResponse | null>(null);
  const [selected, setSelected] = useState<VibeRunDetail | null>(null);
  const [text, setText] = useState('');
  const [mode, setMode] = useState<VibeMode>('single');
  const [presets, setPresets] = useState<Record<string, { mode: VibeMode; max_iterations: number; apply: boolean }> | null>(null);
  const [apply, setApply] = useState(false);
  const [maxIter, setMaxIter] = useState(3);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [autoCycles, setAutoCycles] = useState<VibeAutoCycle[]>([]);
  const [autoMetrics, setAutoMetrics] = useState<VibeAutoMetricsResponse | null>(null);
  const [autoText, setAutoText] = useState('');
  const [autoMaxTasks, setAutoMaxTasks] = useState(5);
  const [autoMaxHours, setAutoMaxHours] = useState(8);
  const [autoMaxTph, setAutoMaxTph] = useState(20);
  const [autoApply, setAutoApply] = useState(false);
  const [autoCouncil, setAutoCouncil] = useState(false);
  const [selfcheck, setSelfcheck] = useState<SelfCheckVerdict | null>(null);
  const [scBusy, setScBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [s, r, j, m, ac, am, om] = await Promise.all([
      getJson<VibeStatusResponse>('/api/vibe/status'),
      getJson<VibeRunsResponse>('/api/vibe/runs?limit=30'),
      getJson<VibeJournalResponse>('/api/vibe/journal?limit=40'),
      getJson<VibeMetricsResponse>('/api/vibe/metrics'),
      getJson<VibeAutoCyclesResponse>('/api/vibe/auto/cycles?limit=20'),
      getJson<VibeAutoMetricsResponse>('/api/vibe/auto/metrics'),
      getJson<ObsMetricsResponse>('/api/obs/metrics'),
    ]);
    if (s && s.success) setStatus(s);
    if (r && r.success) setRuns(r.runs);
    if (j && j.success) setJournal(j.journal);
    if (m && m.success) setMetrics(m);
    if (ac && ac.success) setAutoCycles(ac.cycles);
    if (am && am.success) setAutoMetrics(am);
    if (om && om.success) setObsMetrics(om);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  const loadSelfcheck = useCallback(async () => {
    const r = await getJson<SelfCheckStatusResponse>('/api/vibe/selfcheck/status');
    if (r && r.success) setSelfcheck(r.selfcheck);
  }, []);

  useEffect(() => {
    void loadSelfcheck();
  }, [loadSelfcheck]);

  const loadPresets = useCallback(async () => {
    const r = await getJson<{ success: boolean; presets: Record<string, { mode: VibeMode; max_iterations: number; apply: boolean }> }>('/api/vibe/presets');
    if (r && r.success) setPresets(r.presets);
  }, []);

  useEffect(() => {
    void loadPresets();
  }, [loadPresets]);

  const applyPreset = (name: string) => {
    const p = presets?.[name];
    if (!p) return;
    setMode(p.mode);
    setMaxIter(p.max_iterations);
    setApply(!!p.apply);
    say(true, `пресет ${name}: mode=${p.mode}, max_iterations=${p.max_iterations}, apply=${!!p.apply}`);
  };

  const onSelfCheck = async (run: VibeRun) => {
    setScBusy(true);
    const r = await postJson<SelfCheckRunResponse>('/api/vibe/selfcheck/run', { run_id: run.run_id });
    setScBusy(false);
    if (r && r.success && r.selfcheck) {
      setSelfcheck(r.selfcheck);
      say(r.selfcheck.verdict === 'pass', `self-check: ${r.selfcheck.verdict} (${r.selfcheck.duration_ms} мс)${r.selfcheck.reasons.length ? ' — ' + r.selfcheck.reasons.join('; ') : ''}`);
      void refresh();
    } else {
      say(false, 'self-check не вернул результат');
    }
  };

  const selectRun = useCallback(async (runId: string) => {
    const d = await getJson<VibeRunDetailResponse>(`/api/vibe/runs/${encodeURIComponent(runId)}`);
    if (d && d.success) setSelected(d as VibeRunDetail);
  }, []);

  const say = (ok: boolean, text: string) => setNotice({ kind: ok ? 'ok' : 'err', text });

  const onRun = async () => {
    if (!text.trim()) {
      say(false, 'Введите задачу');
      return;
    }
    setBusy(true);
    if (mode === 'pipeline') {  // lane36 R-111: варианты → self-check → judge (patch без автоприменения)
      const pr = await postJson<VibePipelineResponse>('/api/vibe/pipeline/run', { request: text.trim() });
      setBusy(false);
      if (!pr) {
        say(false, 'нет ответа от /api/vibe/pipeline/run');
      } else if (pr.success) {
        const passed = (pr.subtasks || []).filter((t) => t.ok).length;
        say(true, `pipeline: ${passed}/${(pr.subtasks || []).length} subtask(s) ок, patch ${pr.patch?.patch_id || '—'} (self-check пройден, дальше PATCHMASTER)`);
      } else {
        say(false, `pipeline: ${pr.error || pr.code || 'нет победителя после self-check'}`);
      }
      await refresh();
      return;
    }
    const r = await postJson<VibeRunResponse>('/api/vibe/run', {
      request: text.trim(),
      mode,
      apply,
      max_iterations: maxIter,
    });
    setBusy(false);
    if (!r) {
      say(false, 'нет ответа от /api/vibe/run');
    } else if (r.success) {
      say(true, `run ${r.run?.run_id?.slice(-12)} → ${r.run?.status}`);
    } else if (r.code === 'confirmation_required') {
      say(false, `CRITICAL targets: ${(r.critical_targets || []).join(', ')} — подтвердите (Confirm) и примените (Apply)`);
    } else {
      say(false, r.error || r.code || 'run failed');
    }
    await refresh();
  };

  const onApply = async (run: VibeRun) => {
    setBusy(true);
    let token: string | undefined;
    if (run.confirmation_required) {
      const c = await postJson<VibeRunResponse>(`/api/vibe/runs/${run.run_id}/confirm`, {});
      if (!c || !c.success || !c.confirmation_id) {
        setBusy(false);
        say(false, 'не удалось получить confirmation token');
        await refresh();
        return;
      }
      token = c.confirmation_id;
    }
    const r = await postJson<VibeRunResponse>(`/api/vibe/runs/${run.run_id}/apply`, {
      confirmation_token: token,
    });
    setBusy(false);
    if (r && r.success) say(true, `apply ok: ${r.run?.status}`);
    else say(false, r?.error || r?.code || 'apply failed');
    await refresh();
    await selectRun(run.run_id);
  };

  const onResume = async (run: VibeRun) => {
    setBusy(true);
    const r = await postJson<VibeRunResponse>(`/api/vibe/runs/${run.run_id}/resume`, {});
    setBusy(false);
    say(Boolean(r?.success), r?.success ? `resume → ${r.run?.status}` : r?.error || 'resume failed');
    await refresh();
  };

  const onCancel = async (run: VibeRun) => {
    const r = await callWithConfirmation(
      async (tok) => (await postJson<VibeRunResponse & { code?: string; confirmation_id?: string }>(`/api/vibe/runs/${run.run_id}/cancel`, { confirmation_token: tok || undefined })) ?? { success: false },
      `Отменить run ${String(run.run_id).slice(-8)}?`);
    say(Boolean(r?.success), r?.success ? 'cancelled' : r?.error || 'cancel failed');
    await refresh();
  };

  const onFeedback = async (run: VibeRun, verdict: 'thumbs_down' | 'ok') => {
    setBusy(true);
    const r = await postJson<VibeRunResponse>(`/api/vibe/runs/${run.run_id}/feedback`, { verdict });
    setBusy(false);
    say(Boolean(r?.success), r?.success ? `feedback ${verdict} → ${r.run?.status}` : r?.error || 'feedback failed');
    await refresh();
    await selectRun(run.run_id);
  };

  const onAutoStart = async () => {
    if (!autoText.trim()) {
      say(false, 'Введите задачу для автономного цикла');
      return;
    }
    setBusy(true);
    const r = await postJson<VibeAutoStartResponse>('/api/vibe/auto/start', {
      task: autoText.trim(),
      mode,
      apply: autoApply,
      council: autoCouncil,
      max_tasks: autoMaxTasks,
      max_hours: autoMaxHours,
      max_tasks_per_hour: autoMaxTph,
      background: true,
    });
    setBusy(false);
    if (!r) {
      say(false, 'нет ответа от /api/vibe/auto/start');
    } else if (r.success) {
      say(true, `auto-цикл ${r.cycle?.cycle_id?.slice(-12)} запущен (background)`);
    } else if (r.code === 'confirmation_required') {
      say(false, `CRITICAL-шаг: подтвердите run ${String(r.run_id || '').slice(-12)} (Confirm) и нажмите Resume цикла с token`);
    } else {
      say(false, r.error || r.code || 'auto start failed');
    }
    await refresh();
  };

  const onAutoStop = async (cycle: VibeAutoCycle) => {
    const r = await postJson<VibeAutoActionResponse>(`/api/vibe/auto/${cycle.cycle_id}/stop`, {});
    say(Boolean(r?.success), r?.success ? `kill-switch: ${r.cycle?.status}` : r?.error || 'stop failed');
    await refresh();
  };

  const onAutoResume = async (cycle: VibeAutoCycle) => {
    setBusy(true);
    let token: string | undefined;
    if (cycle.status === 'awaiting_confirmation') {
      const step = cycle.plan[cycle.current];
      if (step?.run_id) {
        const c = await postJson<VibeRunResponse>(`/api/vibe/runs/${step.run_id}/confirm`, {});
        if (c && c.success && c.confirmation_id) token = c.confirmation_id;
      }
    }
    const r = await postJson<VibeAutoActionResponse>(`/api/vibe/auto/${cycle.cycle_id}/resume`, {
      confirmation_token: token,
    });
    setBusy(false);
    if (r && r.success) say(true, `resume → ${r.cycle?.status}`);
    else say(false, r?.error || r?.code || 'resume failed');
    await refresh();
  };

  const onAutoKillAll = async () => {
    const r = await callWithConfirmation(
      async (tok) => (await postJson<VibeAutoActionResponse & { code?: string; confirmation_id?: string }>('/api/vibe/auto/kill', { confirmation_token: tok || undefined })) ?? { success: false },
      'KILL-SWITCH: остановить все running-циклы?');
    say(Boolean(r?.success), r?.success ? `kill-all: остановлено ${(r as any).killed ?? 0}` : (r as any)?.error || 'kill failed');
    await refresh();
  };

  const m = metrics?.metrics;
  const rate = m?.vibe_first_iteration_success_rate;
  const am = autoMetrics?.metrics;
  const vm = obsMetrics?.metrics?.vibe;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 flex-wrap">
        <h2 className="text-lg font-bold">Vibe — vibe-coding цикл (VIBE-01/02/03, R-054..R-056) · checkpoint/resume R-058</h2>
        {status && (
          <>
            <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">
              runs: {status.status.runs_total} (active {status.status.active.length})
            </span>
            {selfcheck && !selfcheck.never_run && (
              <span
                className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
                  selfcheck.verdict === 'pass'
                    ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                    : 'bg-red-500/10 border-red-500/40 text-red-300'
                }`}
                title={(selfcheck.reasons || []).join('; ') || 'последний self-check'}
              >
                self-check: {selfcheck.verdict}
              </span>
            )}
            <span
              className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
                rate != null && rate >= (m?.target_first_iteration_success ?? 0.4)
                  ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                  : 'bg-amber-500/10 border-amber-500/40 text-amber-300'
              }`}
              title="vibe_first_iteration_success (цель Phase C ≥ 40%)"
            >
              1st-iter success: {rate == null ? '—' : `${Math.round(rate * 100)}%`}
            </span>
          </>
        )}
      </div>

      {vm && (
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="flex items-center gap-2 flex-wrap">
            <h3 className="text-xs font-bold text-gray-300">
              R-094 · vibe-метрики поверх OBS-01 · /api/obs/metrics{obsMetrics?.correlation_id ? ` · cid ${obsMetrics.correlation_id}` : ''}
            </h3>
            {!vm.available && (
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-amber-500/10 border-amber-500/40 text-amber-300">
                недоступно{vm.error ? `: ${vm.error}` : ''}
              </span>
            )}
            {vm.available && (
              <>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">runs: {vm.runs_total}</span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">success: {vm.runs_success}</span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-cyan-500/10 border-cyan-500/40 text-cyan-300">
                  1st-iter: {vm.first_iteration_success_rate == null ? '—' : `${Math.round(vm.first_iteration_success_rate * 100)}%`}
                </span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">
                  avg run: {vm.avg_run_duration_sec == null ? '—' : `${vm.avg_run_duration_sec}s`}
                </span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">tokens: {vm.tokens_total}</span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">
                  cost: ${vm.cost_usd_total.toFixed(4)}
                </span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-orange-500/10 border-orange-500/40 text-orange-300">escalations: {vm.escalations}</span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">heal retries: {vm.heal_retries}</span>
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">cancelled: {vm.cancelled}</span>
              </>
            )}
          </div>
        </div>
      )}

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <textarea
          value={text}
          onChange={e => setText(e.target.value)}
          rows={3}
          placeholder="Опишите задачу голосом/текстом: «добавь таб Vibe в header», «почини typecheck»… Цикл: skill match → route → генерация патча → preview/self-check (tsc/pytest overlay) → apply через PATCHMASTER (CRITICAL — с confirmation)."
          className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm focus:border-cyan-500/60 outline-none"
        />
        <div className="flex items-center gap-3 flex-wrap">
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            mode
            <select
              value={mode}
              onChange={e => setMode(e.target.value as VibeMode)}
              className="bg-gray-950 border border-gray-700 rounded-md px-2 py-1 text-xs"
            >
              <option value="single">single (VIBE-01)</option>
              <option value="orchestrated">orchestrated (VIBE-02: multi-model + judge)</option>
              <option value="pipeline">pipeline (R-111: варианты → self-check → judge)</option>
            </select>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            preset
            <select
              value=""
              onChange={(e) => e.target.value && applyPreset(e.target.value)}
              className="bg-gray-950 border border-gray-700 rounded-md px-2 py-1 text-xs"
              title="R-122: пресеты vibe-цикла (data/vibe/presets.json)"
            >
              <option value="">— выбрать —</option>
              {presets && Object.keys(presets).map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
          </label>

          </label>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            max iterations
            <input
              type="number"
              min={1}
              max={10}
              value={maxIter}
              onChange={e => setMaxIter(Math.max(1, Math.min(10, parseInt(e.target.value, 10) || 1)))}
              className="w-16 bg-gray-950 border border-gray-700 rounded-md px-2 py-1 text-xs"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            <input type="checkbox" checked={apply} onChange={e => setApply(e.target.checked)} />
            apply сразу (CRITICAL — потребует confirmation)
          </label>
          <button
            onClick={() => void onRun()}
            disabled={busy}
            className={btn('bg-cyan-500/15 border-cyan-400/60 text-cyan-300 hover:bg-cyan-500/25 disabled:opacity-40')}
          >
            ▶ Запустить vibe-цикл
          </button>
          {notice && (
            <span className={`text-xs ${notice.kind === 'ok' ? 'text-emerald-300' : 'text-red-300'}`}>{notice.text}</span>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4 space-y-3">
        <div className="flex items-center gap-2 flex-wrap">
          <h3 className="text-sm font-bold">AUTO (R-064) — автономный долгий цикл: задача → план → шаги → self-check → продолжение</h3>
          {am && (
            <>
              <span
                className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-cyan-500/10 border-cyan-500/40 text-cyan-300"
                title="auto_loop_tasks_per_hour (лимит max_tasks_per_hour; kill-switch останавливает цикл)"
              >
                tasks/h: {am.auto_loop_tasks_per_hour}
              </span>
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">
                cycles: {autoCycles.length}
              </span>
              {am.global_kill && (
                <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-red-500/10 border-red-500/40 text-red-300">kill-switch активен</span>
              )}
            </>
          )}
        </div>
        <textarea
          value={autoText}
          onChange={e => setAutoText(e.target.value)}
          rows={2}
          placeholder="Цель цикла: «почини typecheck, добавь тесты, прогоняй пока не станет зелёным» — план разобьёт LLM, каждый шаг — vibe-run с self-check; CRITICAL-шаги требуют confirmation token."
          className="w-full rounded-lg bg-gray-950 border border-gray-700 px-3 py-2 text-sm focus:border-cyan-500/60 outline-none"
        />
        <div className="flex items-center gap-3 flex-wrap">
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            max tasks
            <input
              type="number"
              min={1}
              max={20}
              value={autoMaxTasks}
              onChange={e => setAutoMaxTasks(Math.max(1, Math.min(20, parseInt(e.target.value, 10) || 1)))}
              className="w-16 bg-gray-950 border border-gray-700 rounded-md px-2 py-1 text-xs"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            max hours
            <input
              type="number"
              min={0.1}
              max={24}
              step={0.5}
              value={autoMaxHours}
              onChange={e => setAutoMaxHours(Math.max(0.1, Math.min(24, parseFloat(e.target.value) || 8)))}
              className="w-16 bg-gray-950 border border-gray-700 rounded-md px-2 py-1 text-xs"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            max tasks/h
            <input
              type="number"
              min={1}
              max={120}
              value={autoMaxTph}
              onChange={e => setAutoMaxTph(Math.max(1, Math.min(120, parseInt(e.target.value, 10) || 20)))}
              className="w-16 bg-gray-950 border border-gray-700 rounded-md px-2 py-1 text-xs"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            <input type="checkbox" checked={autoApply} onChange={e => setAutoApply(e.target.checked)} />
            apply шагов (CRITICAL — через token)
          </label>
          <label className="flex items-center gap-1.5 text-xs text-gray-300">
            <input type="checkbox" checked={autoCouncil} onChange={e => setAutoCouncil(e.target.checked)} />
            council (R-057) на спорных шагах
          </label>
          <button
            onClick={() => void onAutoStart()}
            disabled={busy}
            className={btn('bg-violet-500/15 border-violet-400/60 text-violet-300 hover:bg-violet-500/25 disabled:opacity-40')}
          >
            ⏵ Запустить AUTO-цикл
          </button>
          <button
            onClick={() => void onAutoKillAll()}
            className={btn('bg-red-500/10 border-red-500/50 text-red-300 hover:bg-red-500/20')}
            title="kill-switch: остановить все running-циклы между шагами"
          >
            ⏹ Kill all
          </button>
        </div>
        {autoCycles.length > 0 && (
          <div className="divide-y divide-gray-800/70 max-h-[260px] overflow-y-auto rounded-lg border border-gray-800">
            {autoCycles.map(c => (
              <div key={c.cycle_id} className="px-3 py-2 space-y-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border whitespace-nowrap ${AUTO_STATUS_STYLE[c.status] || 'bg-gray-800 border-gray-700 text-gray-400'}`}>
                    {c.status}
                  </span>
                  <span className="text-[11px] font-mono text-gray-400">{c.cycle_id.slice(-12)}</span>
                  <span className="text-[11px] text-gray-500">
                    шаг {c.current + 1}/{c.plan.length} · done {c.counters.tasks_done} · failed {c.counters.tasks_failed}
                    {c.council ? ' · council' : ''}
                  </span>
                  {c.kill_switch && c.status !== 'killed' && (
                    <span className="text-[11px] px-1.5 py-0.5 rounded bg-red-500/10 border border-red-500/40 text-red-300">kill-switch</span>
                  )}
                </div>
                <div className="text-xs text-gray-400 line-clamp-1">{c.task}</div>
                {c.error && <div className="text-[11px] text-red-300/90 line-clamp-1">{c.error}</div>}
                <div className="flex items-center gap-1.5 flex-wrap">
                  {c.status === 'running' && (
                    <button onClick={() => void onAutoStop(c)} className={btn('bg-red-500/10 border-red-500/50 text-red-300 hover:bg-red-500/20')}>
                      ⏹ Stop (kill-switch)
                    </button>
                  )}
                  {(c.status === 'awaiting_confirmation' || c.status === 'running') && (
                    <button onClick={() => void onAutoResume(c)} disabled={busy} className={btn('bg-cyan-500/10 border-cyan-500/40 text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40')}>
                      Resume (kill -9 → checkpoint)
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60">
          <div className="px-4 py-2 border-b border-gray-800 text-sm font-semibold">Runs</div>
          <div className="divide-y divide-gray-800/70 max-h-[420px] overflow-y-auto">
            {runs.length === 0 && <div className="px-4 py-6 text-sm text-gray-500">Нет runs — запустите первый vibe-цикл.</div>}
            {runs.map(r => (
              <div key={r.run_id} className="px-4 py-2.5 space-y-1.5">
                <div className="flex items-center gap-2 flex-wrap">
                  {statusChip(r.status)}
                  <span className="text-[11px] font-mono text-gray-400">{r.run_id.slice(-12)}</span>
                  <span className="text-[11px] text-gray-500">{r.mode}</span>
                  {r.skill && <span className="text-[11px] px-1.5 py-0.5 rounded bg-violet-500/10 border border-violet-500/30 text-violet-300">skill: {r.skill.name}</span>}
                  {r.route && (r.route.model || r.route.provider) && (
                    <span className="text-[11px] px-1.5 py-0.5 rounded bg-gray-800 border border-gray-700 text-gray-300 font-mono">
                      {r.route.provider}/{r.route.model}
                    </span>
                  )}
                  <span className="text-[11px] text-gray-500">attempts: {r.attempts.length}</span>
                  {r.confirmation_required && r.status !== 'applied' && (
                    <span className="text-[11px] px-1.5 py-0.5 rounded bg-orange-500/10 border border-orange-500/40 text-orange-300">confirmation required</span>
                  )}
                </div>
                <div className="text-xs text-gray-400 line-clamp-2">{r.request}</div>
                {r.error && <div className="text-[11px] text-red-300/90 line-clamp-2">{r.error}</div>}
                <div className="flex items-center gap-1.5 flex-wrap">
                  <button onClick={() => void selectRun(r.run_id)} className={btn('bg-gray-800 border-gray-700 text-gray-300 hover:border-gray-500')}>
                    детали
                  </button>
                  {r.status === 'preview_ready' && (
                    <button onClick={() => void onApply(r)} disabled={busy} className={btn('bg-emerald-500/15 border-emerald-400/60 text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-40')}>
                      Apply (PATCHMASTER)
                    </button>
                  )}
                  {(r.status === 'running' || r.status === 'failed' || r.status === 'escalated') && (
                    <button onClick={() => void onResume(r)} disabled={busy} className={btn('bg-cyan-500/10 border-cyan-500/40 text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-40')}>
                      Resume
                    </button>
                  )}
                  {r.status === 'running' && (
                    <button onClick={() => void onCancel(r)} className={btn('bg-gray-800 border-gray-700 text-gray-400 hover:border-red-500/50 hover:text-red-300')}>
                      Cancel
                    </button>
                  )}
                  {r.status === 'preview_ready' && (
                    <button onClick={() => void onFeedback(r, 'thumbs_down')} disabled={busy} className={btn('bg-orange-500/10 border-orange-500/40 text-orange-300 hover:bg-orange-500/20 disabled:opacity-40')}>
                      👎 self-heal
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-gray-800 bg-gray-900/60">
          <div className="px-4 py-2 border-b border-gray-800 text-sm font-semibold">
            {selected ? `Run ${selected.run.run_id.slice(-12)}` : 'Детали run / journal'}
          </div>
          <div className="p-4 space-y-3 max-h-[420px] overflow-y-auto text-xs">
            {selected && selected.success && (
              <>
                <div className="flex items-center gap-2 flex-wrap">
                  {statusChip(selected.run.status)}
                  <span className="text-gray-400">step: {selected.run.step}</span>
                  {selected.checkpoint && !selected.checkpoint.error && (
                    <span
                      className="text-[11px] px-1.5 py-0.5 rounded bg-cyan-500/10 border border-cyan-500/30 text-cyan-300"
                      title="per-run checkpoint (data/vibe/checkpoints/<run_id>.json, atomic write, fail closed) — kill -9 → resume читает его с диска"
                    >
                      ckpt: {selected.checkpoint.step} · {selected.checkpoint.saved_at}
                    </span>
                  )}
                  {selected.checkpoint && selected.checkpoint.error && (
                    <span
                      className="text-[11px] px-1.5 py-0.5 rounded bg-red-500/10 border border-red-500/40 text-red-300"
                      title="checkpoint fail closed (unknown schema_version / corrupt) — резюме отклонено"
                    >
                      ckpt: {selected.checkpoint.error}
                    </span>
                  )}
                  {selected.run.route && (
                    <span className="text-gray-400 font-mono">{selected.run.route.provider}/{selected.run.route.model} — {selected.run.route.reason}</span>
                  )}
                </div>
                <div className="text-gray-300 whitespace-pre-wrap">{selected.run.request}</div>
                {selected.run.attempts.length > 0 && (
                  <div>
                    <div className="font-semibold text-gray-300 mb-1">attempts ({selected.run.attempts.length})</div>
                    <div className="space-y-1">
                      {selected.run.attempts.map((a: any) => (
                        <div key={a.attempt} className={`rounded-md border px-2 py-1 ${a.ok ? 'border-emerald-500/30 bg-emerald-500/5' : 'border-red-500/30 bg-red-500/5'}`}>
                          <span className="font-mono text-gray-400">#{a.attempt}</span>{' '}
                          <span className="font-mono">{a.provider}/{a.model}</span>{' '}
                          <span className={a.ok ? 'text-emerald-300' : 'text-red-300'}>{a.ok ? 'ok' : a.signal || 'fail'}</span>
                          {a.error && <span className="text-red-300/80"> — {a.error}</span>}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                {selected.run.patch && (
                  <div>
                    <div className="font-semibold text-gray-300 mb-1">patch {selected.run.patch.patch_id}</div>
                    <div className="space-y-1">
                      {(selected.run.patch.operations || []).map((op: any, i: number) => (
                        <div key={i} className="rounded-md bg-gray-950 border border-gray-800 px-2 py-1 font-mono text-[11px] text-gray-300">
                          {String(op.type || '?')} → {String(op.target_file || '?')}
                        </div>
                      ))}
                    </div>
                    {selected.run.preview && (
                      <div className="mt-1 text-gray-500">preview: {String((selected.run.preview as Record<string, unknown>).message || (selected.run.preview.success ? 'ok' : 'failed'))}</div>
                    )}
                    {selected.run.self_check && (
                      <div className="text-gray-500">self-check: {String((selected.run.self_check as Record<string, unknown>).message || (selected.run.self_check.success ? 'ok' : 'failed'))}</div>
                    )}
                    {selected.run.patch && (
                      <div className="mt-1 flex items-center gap-2 flex-wrap">
                        <button className={btn('')} disabled={scBusy} onClick={() => void onSelfCheck(selected.run)}>
                          {scBusy ? 'self-check…' : 'Self-check (песочница)'}
                        </button>
                        {selected.run.selfcheck_full && (
                          <span className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
                            selected.run.selfcheck_full.verdict === 'pass'
                              ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                              : 'bg-red-500/10 border-red-500/40 text-red-300'
                          }`}>
                            self-check: {selected.run.selfcheck_full.verdict}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                )}
                {selected.run.error && <div className="text-red-300">{selected.run.error}</div>}
                <div>
                  <div className="font-semibold text-gray-300 mb-1">journal run</div>
                  <div className="space-y-0.5 font-mono text-[11px] text-gray-500">
                    {selected.journal.map((e: any, i: number) => (
                      <div key={i}>{e.ts} {e.kind} {String(e.step || '')} {String(e.status || '')}</div>
                    ))}
                  </div>
                </div>
              </>
            )}
            {!selected && (
              <div className="space-y-0.5 font-mono text-[11px] text-gray-500">
                {journal.map((e: any, i: number) => (
                  <div key={i}>{e.ts} {e.kind} {e.run_id ? String(e.run_id).slice(-12) : ''} {String(e.step || '')}</div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
