import { useCallback, useEffect, useState } from 'react';
import type {
  VibeJournalEntry,
  VibeJournalResponse,
  VibeMode,
  VibeMetricsResponse,
  VibeRun,
  VibeRunDetailResponse,
  VibeRunResponse,
  VibeRunsResponse,
  VibeStatusResponse,
} from '../../types';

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
  const [selected, setSelected] = useState<VibeRunDetail | null>(null);
  const [text, setText] = useState('');
  const [mode, setMode] = useState<VibeMode>('single');
  const [apply, setApply] = useState(false);
  const [maxIter, setMaxIter] = useState(3);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const refresh = useCallback(async () => {
    const [s, r, j, m] = await Promise.all([
      getJson<VibeStatusResponse>('/api/vibe/status'),
      getJson<VibeRunsResponse>('/api/vibe/runs?limit=30'),
      getJson<VibeJournalResponse>('/api/vibe/journal?limit=40'),
      getJson<VibeMetricsResponse>('/api/vibe/metrics'),
    ]);
    if (s && s.success) setStatus(s);
    if (r && r.success) setRuns(r.runs);
    if (j && j.success) setJournal(j.journal);
    if (m && m.success) setMetrics(m);
  }, []);

  useEffect(() => {
    void refresh();
    const t = window.setInterval(() => void refresh(), 10000);
    return () => window.clearInterval(t);
  }, [refresh]);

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
    const r = await postJson<VibeRunResponse>(`/api/vibe/runs/${run.run_id}/cancel`, {});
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

  const m = metrics?.metrics;
  const rate = m?.vibe_first_iteration_success_rate;

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 flex-wrap">
        <h2 className="text-lg font-bold">Vibe — vibe-coding цикл (VIBE-01/02/03, R-054..R-056) · checkpoint/resume R-058</h2>
        {status && (
          <>
            <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">
              runs: {status.status.runs_total} (active {status.status.active.length})
            </span>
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
            </select>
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
