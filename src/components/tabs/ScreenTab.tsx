import { useCallback, useEffect, useState } from 'react';
import ScreenUiaActionsPanel from './ScreenUiaActionsPanel';
import DomainStatusPanel from '../ui/DomainStatusPanel';
import type {
  ScreenCaptureResponse,
  ScreenContext,
  ScreenContextResponse,
  ScreenDescribeResponse,
  ScreenGuardrailsCheckResponse,
  ScreenGuardrailsCheckVerdict,
  ScreenGuardrailsPolicy,
  ScreenGuardrailsPolicyResponse,
  ScreenGuardrailsStatusResponse,
  ScreenIndexQueryMatch,
  ScreenIndexRefreshResponse,
  ScreenIndexStatusResponse,
  ScreenJournalEntry,
  ScreenMetricsResponse,
  ScreenModelsResponse,
  ScreenOcrResponse,
  ScreenShotsResponse,
  ScreenStatusResponse,
} from '../../types';
import { usePoll } from '../../utils/poll';
import { usePrefs } from '../../utils/prefs';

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

function chip(ok: boolean, label: string) {
  return (
    <span
      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
        ok ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-gray-800 border-gray-700 text-gray-400'
      }`}
      title={label}
    >
      {ok ? '●' : '○'} {label}
    </span>
  );
}

function gb(v: number | null | undefined) {
  return v === null || v === undefined ? '—' : `${v} GB`;
}

export default function ScreenTab() {
  const [status, setStatus] = useState<ScreenStatusResponse | null>(null);
  const [models, setModels] = useState<ScreenModelsResponse | null>(null);
  const [metrics, setMetrics] = useState<ScreenMetricsResponse | null>(null);
  const [journal, setJournal] = useState<ScreenJournalEntry[]>([]);
  const [shots, setShots] = useState<ScreenShotsResponse | null>(null);
  const [capture, setCapture] = useState<ScreenCaptureResponse | null>(null);
  const [describe, setDescribe] = useState<ScreenDescribeResponse | null>(null);
  const [ocr, setOcr] = useState<ScreenOcrResponse | null>(null);
  const [prompt, setPrompt] = useState('Опиши экран: перечисли интерактивные элементы (кнопки, поля ввода) с координатами bbox 0..1.');
  const [model, setModel] = useState('');
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState<string | null>(null);
  const [fixing, setFixing] = useState(false);
  // R-086: vision-индекс экрана (core/screen/index.py)
  const [indexStatus, setIndexStatus] = useState<ScreenIndexStatusResponse['index'] | null>(null);
  const [indexQuery, setIndexQuery] = useState('');
  const [indexMatches, setIndexMatches] = useState<ScreenIndexQueryMatch[]>([]);
  const [indexScanned, setIndexScanned] = useState(0);
  const [indexBusy, setIndexBusy] = useState(false);
  // R-088: guardrails (core/screen/guardrails.py, data/screen/guardrails.json)
  const [guardrails, setGuardrails] = useState<ScreenGuardrailsStatusResponse | null>(null);
  const [grBusy, setGrBusy] = useState(false);
  const [grKind, setGrKind] = useState<'apps.whitelist' | 'apps.blacklist' | 'windows.whitelist' | 'windows.blacklist'>('apps.whitelist');
  const [grValue, setGrValue] = useState('');
  const [grAction, setGrAction] = useState('click');
  const [grTarget, setGrTarget] = useState('');
  const [grVerdict, setGrVerdict] = useState<ScreenGuardrailsCheckVerdict | null>(null);
  // R-089: наблюдаемый READ-контекст экрана (GET /api/screen/context, read-only)
  const [screenCtx, setScreenCtx] = useState<ScreenContext | null>(null);
  const [ctxBusy, setCtxBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [s, m, mt, j, sh, ix, gr] = await Promise.all([
      getJson<ScreenStatusResponse>('/api/screen/status'),
      getJson<ScreenModelsResponse>('/api/screen/models'),
      getJson<ScreenMetricsResponse>('/api/screen/metrics?limit=50'),
      getJson<{ success: boolean; journal: ScreenJournalEntry[] }>('/api/screen/journal?limit=30'),
      getJson<ScreenShotsResponse>('/api/screen/shots'),
      getJson<ScreenIndexStatusResponse>('/api/screen/index/status'),
      getJson<ScreenGuardrailsStatusResponse>('/api/screen-auto/guardrails'),
    ]);
    if (s) setStatus(s);
    if (m) setModels(m);
    if (mt) setMetrics(mt);
    if (j && j.success) setJournal(j.journal);
    if (sh) setShots(sh);
    if (ix) setIndexStatus(ix.index);
    if (gr) setGuardrails(gr);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  const run = async (kind: 'capture' | 'describe' | 'ocr') => {
    setBusy(kind);
    setNotice(null);
    try {
      if (kind === 'capture') {
        const r = await postJson<ScreenCaptureResponse>('/api/screen/capture', { monitor: 0, cache: true });
        setCapture(r);
        if (r && !r.success) setNotice(r.error || 'скриншот не получен');
      } else if (kind === 'describe') {
        const r = await postJson<ScreenDescribeResponse>('/api/screen/describe', {
          prompt,
          model: model || undefined,
          monitor: 0,
        });
        setDescribe(r);
        if (r && !r.success) setNotice(r.error || 'vision недоступен');
      } else {
        const r = await postJson<ScreenOcrResponse>('/api/screen/ocr', { monitor: 0 });
        setOcr(r);
        if (r && !r.success) setNotice(r.error || 'OCR недоступен');
      }
      void refresh();
    } finally {
      setBusy('');
    }
  };

  const shotSrc = capture?.png_b64
    ? `data:image/png;base64,${capture.png_b64}`
    : '/api/screen/shot';

  // R-164: авто-установка недостающих backend'ов захвата (mss/pillow/pyautogui) через pip
  const missingCaptureBackends = (status?.backends
    ? Object.entries(status.backends).filter(([k, v]) => (k === 'mss' || k === 'pillow' || k === 'pyautogui') && v === false).map(([k]) => k)
    : []) as string[];

  const fixBackends = async () => {
    setFixing(true);
    setNotice(null);
    try {
      const r = await postJson<import('../../types').ScreenFixBackendsResult>('/api/screen/fix-backends', {});
      if (r) {
        setNotice(r.already_ok
          ? 'Все backend\'ы захвата уже на месте ✅'
          : (r.message || '') + (r.still_missing.length ? ` — остались: ${r.still_missing.join(', ')} (нужен ручной pip install)` : ' ✅'));
      } else {
        setNotice('Не удалось выполнить fix-backends (ошибка сети)');
      }
      await refresh();
    } finally {
      setFixing(false);
    }
  };

  // R-086: refresh vision-индекса (скриншот → локальная VLM → data/screen/index/)
  const runIndexRefresh = async () => {
    setIndexBusy(true);
    setNotice(null);
    try {
      const r = await postJson<ScreenIndexRefreshResponse>('/api/screen/index/refresh', { monitor: 0 });
      if (r && !r.success) setNotice(r.error || `индекс не обновлён (${r.code || 'ошибка'})`);
      await refresh();
    } finally {
      setIndexBusy(false);
    }
  };

  // R-086: query по vision-индексу
  const runIndexQuery = async () => {
    const q = indexQuery.trim();
    if (!q) return;
    setIndexBusy(true);
    try {
      const r = await getJson<import('../../types').ScreenIndexQueryResponse>(`/api/screen/index/query?q=${encodeURIComponent(q)}&limit=20`);
      if (r && r.success) {
        setIndexMatches(r.matches);
        setIndexScanned(r.scanned_docs);
      }
    } finally {
      setIndexBusy(false);
    }
  };

  // R-088: pre-check действия против guardrails (fail-closed; нарушения → OBS-01/journal)
  const runGuardrailsCheck = async () => {
    setGrBusy(true);
    setNotice(null);
    try {
      const r = await postJson<ScreenGuardrailsCheckResponse>('/api/screen-auto/guardrails/check', {
        action: grAction.trim() || undefined,
        params: grTarget.trim() ? { target: grTarget.trim() } : {},
      });
      if (r && r.verdict) setGrVerdict(r.verdict);
      await refresh();
    } finally {
      setGrBusy(false);
    }
  };

  // R-088: добавить запись в whitelist/blacklist политики (mutating — origin-guard на бэкенде)
  const addGuardrailEntry = async () => {
    const value = grValue.trim();
    if (!value || !guardrails) return;
    setGrBusy(true);
    setNotice(null);
    try {
      const policy = JSON.parse(JSON.stringify(guardrails.policy)) as ScreenGuardrailsPolicy;
      const [group, list] = grKind.split('.') as ['apps' | 'windows', 'whitelist' | 'blacklist'];
      if (!policy[group][list].includes(value)) policy[group][list].push(value);
      const r = await postJson<ScreenGuardrailsPolicyResponse>('/api/screen-auto/guardrails/policy', { policy });
      if (r && !r.success) setNotice(r.error || r.code || 'ошибка обновления политики');
      await refresh();
    } finally {
      setGrBusy(false);
      setGrValue('');
    }
  };

  // R-089: READ-контекст экрана «что видит агент» (read-only, redaction паролей)
  const runScreenContext = async () => {
    setCtxBusy(true);
    setNotice(null);
    try {
      const r = await getJson<ScreenContextResponse>('/api/screen/context?max_windows=12&max_depth=4&max_nodes=200');
      if (r && r.success && r.context) setScreenCtx(r.context);
      else if (r) setNotice(r.error || 'контекст недоступен (uia_unavailable)');
    } finally {
      setCtxBusy(false);
    }
  };

  const vram = status?.resources?.vram;
  const ram = status?.resources?.ram;
  const vramUtil = vram?.supported && vram.total_gb ? ((vram.used_gb || 0) / vram.total_gb) : null;

  return (
    <div className="space-y-4">
      <DomainStatusPanel title="Домен DESK (R-125/R-135) — backends / VLM-tier / gate-счётчики" url="/api/screen/domain/status" />
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-lg font-bold text-cyan-300">🖥 Экран — capture + локальная vision + OCR (R-046/R-047)</h2>
        <div className="flex gap-2 flex-wrap">
          <button
            onClick={() => void run('capture')}
            disabled={busy !== ''}
            className="px-3 py-1.5 rounded-lg bg-cyan-600/80 hover:bg-cyan-500 text-white text-xs font-semibold disabled:opacity-50"
          >
            {busy === 'capture' ? '…' : '📸 Скриншот'}
          </button>
          <button
            onClick={() => void run('describe')}
            disabled={busy !== '' || !prompt.trim()}
            className="px-3 py-1.5 rounded-lg bg-indigo-600/80 hover:bg-indigo-500 text-white text-xs font-semibold disabled:opacity-50"
          >
            {busy === 'describe' ? '…' : '👁 Описать (VLM)'}
          </button>
          <button
            onClick={() => void run('ocr')}
            disabled={busy !== ''}
            className="px-3 py-1.5 rounded-lg bg-amber-600/80 hover:bg-amber-500 text-white text-xs font-semibold disabled:opacity-50"
          >
            {busy === 'ocr' ? '…' : '🔍 OCR'}
          </button>
        </div>
      </div>

      {notice && (
        <div className="px-3 py-2 rounded-lg bg-red-500/10 border border-red-500/40 text-red-300 text-xs">{notice}</div>
      )}

      <div className="flex gap-2 flex-wrap">
        {status && Object.entries(status.backends as Record<string, any>).map(([k, v]) =>
          typeof v === 'boolean' ? (
            <span key={k}>{chip(v, k)}</span>
          ) : (
            <span key={k} className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">
              {k}: {(v as string[]).length} моделей
            </span>
          )
        )}
        {vram && <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">VRAM {gb(vram.used_gb)}/{gb(vram.total_gb)}{vramUtil !== null ? ` (${(vramUtil * 100).toFixed(0)}%)` : ''}</span>}
        {ram && <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">RAM {gb(ram.used_gb)}/{gb(ram.total_gb)}</span>}
        {metrics && <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">vram_budget_utilization ≤ {(metrics.targets.vram_budget_utilization_max * 100).toFixed(0)}%</span>}
        {missingCaptureBackends.length > 0 && (
          <button
            onClick={() => void fixBackends()}
            disabled={fixing}
            title={`Нет backend'а захвата: ${missingCaptureBackends.join(', ')} (No module named ...). Установить через pip в текущее окружение?`}
            className="px-2 py-0.5 rounded-md text-[11px] font-bold border bg-amber-500/10 border-amber-500/40 text-amber-300 hover:bg-amber-500/20 disabled:opacity-50"
          >
            {fixing ? '⏳ pip install…' : `🔧 Решить проблему: нет ${missingCaptureBackends.join('/')}`}
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3 space-y-2">
          <div className="text-xs font-semibold text-gray-400 uppercase">Скриншот (кэш: {shots?.shots?.length ?? 0}, MAX 20)</div>
          <div className="flex gap-2">
            <input
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
              placeholder="prompt для VLM…"
            />
            <select
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100 max-w-[180px]"
              title="vision-модель (пусто — VRAM-aware авто-выбор tier)"
            >
              <option value="">auto (VRAM-aware)</option>
              {status && Object.entries(status.vision_tiers as Record<string, any>).map(([tier, t]) => (
                <option key={tier} value={t.model}>{tier}: {t.model} (~{t.vram_gb} GB)</option>
              ))}
            </select>
          </div>
          <img src={shotSrc} alt="screen" className="w-full rounded-lg border border-gray-800 max-h-[420px] object-contain bg-black" />
          {capture?.success && (
            <div className="text-[11px] text-gray-400 font-mono">
              {capture.width}×{capture.height} · {capture.backend} · {capture.bytes} B · {capture.at} · кэш: {capture.cache_path || '—'}
            </div>
          )}
        </div>

        <div className="space-y-3">
          <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
            <div className="text-xs font-semibold text-gray-400 uppercase mb-1">Vision (Qwen2-VL/LLaVA-NeXT, локально)</div>
            {describe?.success ? (
              <div className="space-y-1">
                <div className="text-xs text-gray-200 whitespace-pre-wrap">{describe.text}</div>
                <div className="text-[11px] text-gray-500 font-mono">
                  модель {describe.model} · tier {describe.tier} · VRAM {describe.vram_mb} MB · {describe.elapsed_ms} мс · элементов: {describe.elements?.length ?? 0}
                </div>
                {describe.elements && describe.elements.length > 0 && (
                  <ul className="text-[11px] text-gray-300 space-y-0.5 max-h-40 overflow-auto">
                    {describe.elements.map((el: any, i: number) => (
                      <li key={i} className="font-mono">
                        [{el.role}] {el.label} {Array.isArray(el.bbox) ? `@ ${(el.bbox as number[]).map((n: number) => n.toFixed(2)).join(',')}` : ''}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <div className="text-xs text-gray-500">Нет результата — нажми «Описать (VLM)».</div>
            )}
          </div>

          <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
            <div className="text-xs font-semibold text-gray-400 uppercase mb-1">OCR (Tesseract → PaddleOCR)</div>
            {ocr?.success ? (
              <div className="space-y-1">
                <div className="text-xs text-gray-200 whitespace-pre-wrap max-h-32 overflow-auto">{ocr.text}</div>
                <div className="text-[11px] text-gray-500 font-mono">
                  движок {ocr.engine} · языки {ocr.langs} · слов: {ocr.words} · боксов: {ocr.boxes?.length ?? 0} · {ocr.elapsed_ms} мс
                </div>
              </div>
            ) : (
              <div className="text-xs text-gray-500">Нет результата — нажми «OCR».</div>
            )}
          </div>

          <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
            <div className="text-xs font-semibold text-gray-400 uppercase mb-1">Метрики screen.* (OBS-01)</div>
            <div className="flex gap-1.5 flex-wrap">
              {metrics && Object.entries(metrics.counters as Record<string, any>).map(([k, v]) => (
                <span key={k} className="px-2 py-0.5 rounded-md text-[11px] border bg-gray-800 border-gray-700 text-cyan-300 font-mono">{k}={v}</span>
              ))}
              {metrics && Object.entries(metrics.gauges as Record<string, any>).map(([k, v]) => (
                <span key={k} className="px-2 py-0.5 rounded-md text-[11px] border bg-gray-800 border-gray-700 text-amber-300 font-mono">{k}={typeof v === 'number' ? Math.round(v * 1000) / 1000 : v}</span>
              ))}
              {!metrics && <span className="text-xs text-gray-500">—</span>}
            </div>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="text-xs font-semibold text-gray-400 uppercase mb-1">Модели (каталог + installed)</div>
          <ul className="text-[11px] text-gray-300 space-y-0.5 max-h-40 overflow-auto">
            {models?.models?.map((m: any) => (
              <li key={m.id} className="font-mono">
                {m.installed ? '●' : '○'} [{m.kind}{m.tier ? '/' + m.tier : ''}] {m.model || m.engine || m.id}
                {m.vram_gb ? ` ~${m.vram_gb}GB` : ''}{m.langs ? ` ${m.langs}` : ''}
              </li>
            ))}
          </ul>
        </div>
        <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3">
          <div className="text-xs font-semibold text-gray-400 uppercase mb-1">Журнал (что захватили/описали/распознали)</div>
          <ul className="text-[11px] text-gray-400 space-y-0.5 max-h-40 overflow-auto font-mono">
            {journal.map((j: any, i: number) => (
              <li key={i}>
                {j.ts} [{j.kind}] {j.backend || j.engine || j.model || ''} {j.width ? `${j.width}x${j.height}` : ''} {j.chars ? `${j.chars} chars` : ''} {j.elements !== undefined ? `${j.elements} el` : ''}
              </li>
            ))}
            {journal.length === 0 && <li>пусто</li>}
          </ul>
        </div>
      </div>

      {/* R-086: vision-индекс экрана (скриншот → локальная VLM → data/screen/index/) */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3 space-y-2">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div className="text-xs font-semibold text-gray-400 uppercase">
            Vision-индекс экрана (R-086 · data/screen/index/)
            {indexStatus && (
              <span className="ml-2 normal-case font-mono text-gray-500 normal-case">
                {indexStatus.available
                  ? `latest ${indexStatus.latest?.at} · эл.: ${indexStatus.latest?.elements} · ${indexStatus.latest?.model ?? ''} (${indexStatus.latest?.tier ?? ''}) · entries: ${indexStatus.entries}`
                  : 'индекс пуст'}
              </span>
            )}
          </div>
          <button
            onClick={() => void runIndexRefresh()}
            disabled={indexBusy}
            title="Скриншот → локальная VLM (VRAM-aware) → структурированный контур в data/screen/index/"
            className="px-3 py-1.5 rounded-lg bg-violet-600/80 hover:bg-violet-500 text-white text-xs font-semibold disabled:opacity-50"
          >
            {indexBusy ? '…' : 'Обновить индекс (VLM)'}
          </button>
        </div>
        <div className="flex gap-2">
          <input
            value={indexQuery}
            onChange={(e) => setIndexQuery(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') void runIndexQuery(); }}
            className="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
            placeholder="поиск по индексу экрана: например «Сохранить»…"
          />
          <button
            onClick={() => void runIndexQuery()}
            disabled={indexBusy || !indexQuery.trim()}
            className="px-3 py-1.5 rounded-lg bg-gray-700 hover:bg-gray-600 text-gray-200 text-xs font-semibold disabled:opacity-50"
          >
            Найти
          </button>
        </div>
        {indexMatches.length > 0 && (
          <ul className="text-[11px] text-gray-300 space-y-0.5 max-h-40 overflow-auto font-mono">
            {indexMatches.map((m, i) => (
              <li key={i}>
                {m.score.toFixed(2)} [{m.kind}{m.role ? '/' + m.role : ''}] {m.label}
                {m.text ? ` — ${m.text}` : ''}{m.state ? ` (${m.state})` : ''}
                {m.bbox_abs ? ` @ ${m.bbox_abs.join(',')}` : ''}
              </li>
            ))}
          </ul>
        )}
        {indexQuery.trim() && indexMatches.length === 0 && !indexBusy && (
          <div className="text-[11px] text-gray-500">совпадений нет (scanned docs: {indexScanned})</div>
        )}
        {indexStatus?.latest?.summary && (
          <div className="text-[11px] text-gray-400">summary: {indexStatus.latest.summary}</div>
        )}
      </div>

      {/* R-088: guardrails экранных действий (core/screen/guardrails.py, data/screen/guardrails.json) */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3 space-y-2">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div className="text-xs font-semibold text-gray-400 uppercase">
            Guardrails (R-088 · {guardrails?.policy_path ?? 'data/screen/guardrails.json'} · fail-closed)
            {guardrails && (
              <span className="ml-2 normal-case font-mono text-gray-500">
                state={guardrails.state} · violations: {guardrails.violations.total}
                {Object.entries(guardrails.violations.by_reason).map(([r, n]) => ` ${r}=${n}`).join('')}
              </span>
            )}
          </div>
        </div>
        <div className="flex gap-1.5 flex-wrap">
          {guardrails && <span>{chip(guardrails.policy.enabled, 'enabled')}</span>}
          {guardrails && (
            <span className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${guardrails.policy.unknown === 'block' ? 'bg-red-500/10 border-red-500/40 text-red-300' : 'bg-gray-800 border-gray-700 text-gray-300'}`}>
              unknown={guardrails.policy.unknown}
            </span>
          )}
          {guardrails && (
            <>
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">apps wl={guardrails.policy.apps.whitelist.length} bl={guardrails.policy.apps.blacklist.length}</span>
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">windows wl={guardrails.policy.windows.whitelist.length} bl={guardrails.policy.windows.blacklist.length}</span>
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">system_windows.block={String(guardrails.policy.system_windows.block)}</span>
              <span className="px-2 py-0.5 rounded-md text-[11px] font-semibold border bg-gray-800 border-gray-700 text-gray-300">sensitive.block={String(guardrails.policy.sensitive.block)}</span>
            </>
          )}
        </div>
        <div className="flex gap-2 flex-wrap">
          <input
            value={grAction}
            onChange={(e) => setGrAction(e.target.value)}
            className="w-28 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
            placeholder="action (click)"
            title="действие screen.* для pre-check"
          />
          <input
            value={grTarget}
            onChange={(e) => setGrTarget(e.target.value)}
            className="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
            placeholder="target (напр. «Сохранить» или PasswordBox — будет заблокировано)"
          />
          <button
            onClick={() => void runGuardrailsCheck()}
            disabled={grBusy}
            className="px-3 py-1.5 rounded-lg bg-rose-600/80 hover:bg-rose-500 text-white text-xs font-semibold disabled:opacity-50"
          >
            {grBusy ? '…' : '🛡 Проверить (R-088)'}
          </button>
        </div>
        {grVerdict && (
          <div className={`px-2 py-1.5 rounded-lg text-[11px] font-mono border ${grVerdict.allowed ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-red-500/10 border-red-500/40 text-red-300'}`}>
            {grVerdict.allowed ? 'ALLOWED' : 'BLOCKED'} · action={grVerdict.action ?? '—'} · reasons: {grVerdict.reasons.join(', ') || '—'}
          </div>
        )}
        <div className="flex gap-2 flex-wrap">
          <select
            value={grKind}
            onChange={(e) => setGrKind(e.target.value as typeof grKind)}
            className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
          >
            <option value="apps.whitelist">apps.whitelist (process, напр. chrome.exe)</option>
            <option value="apps.blacklist">apps.blacklist</option>
            <option value="windows.whitelist">windows.whitelist (title)</option>
            <option value="windows.blacklist">windows.blacklist</option>
          </select>
          <input
            value={grValue}
            onChange={(e) => setGrValue(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') void addGuardrailEntry(); }}
            className="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
            placeholder="значение…"
          />
          <button
            onClick={() => void addGuardrailEntry()}
            disabled={grBusy || !grValue.trim()}
            className="px-3 py-1.5 rounded-lg bg-gray-700 hover:bg-gray-600 text-gray-200 text-xs font-semibold disabled:opacity-50"
          >
            Добавить в политику
          </button>
        </div>
      </div>

      {/* R-089: наблюдаемый READ-режим — «что видит агент» (GET /api/screen/context, read-only, redaction паролей) */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3 space-y-2">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div className="text-xs font-semibold text-gray-400 uppercase">
            🧿 Что видит агент (R-089 · GET /api/screen/context · read-only)
            {screenCtx && (
              <span className="ml-2 normal-case font-mono text-gray-500">
                {screenCtx.at} · окон: {screenCtx.windows.length} · узлов: {screenCtx.tree.length} · {screenCtx.elapsed_ms} мс
              </span>
            )}
          </div>
          <button
            onClick={() => void runScreenContext()}
            disabled={ctxBusy}
            title="Read-only snapshot: список окон + UIA-дерево активного окна (redaction паролей/SEC-02), correlation_id"
            className="px-3 py-1.5 rounded-lg bg-teal-600/80 hover:bg-teal-500 text-white text-xs font-semibold disabled:opacity-50"
          >
            {ctxBusy ? '…' : '👁 Обновить контекст'}
          </button>
        </div>
        {screenCtx && (
          <>
            <ul className="text-[11px] text-gray-300 space-y-0.5 max-h-32 overflow-auto font-mono">
              {screenCtx.windows.map((w, i) => (
                <li key={i}>
                  {w.active ? '▶' : '·'} [{w.control_type}] «{w.title}» — {w.process}{w.pid ? ` (pid ${w.pid})` : ''}
                </li>
              ))}
            </ul>
            <ul className="text-[11px] text-gray-400 space-y-0.5 max-h-48 overflow-auto font-mono">
              {screenCtx.tree.map((n, i) => (
                <li key={i} style={{ paddingLeft: `${(n.depth - 1) * 12}px` }}>
                  [{n.control_type_name || n.control_type}] {n.sensitive ? '***' : n.name || '(без имени)'}
                  {n.automation_id && !n.sensitive ? ` #${n.automation_id}` : ''}
                </li>
              ))}
              {screenCtx.tree_truncated && <li>… обрезано (max_nodes)</li>}
            </ul>
          </>
        )}
        {!screenCtx && <div className="text-xs text-gray-500">Нажмите «Обновить контекст» — read-only, без записи клавиш/кликов.</div>}
      </div>
      {/* lane22 SCREEN-UIA2 (issue #147): R-087 — UIA-first действия (клик/ввод/hotkeys), vision-fallback */}
      <ScreenUiaActionsPanel />
    </div>
  );
}
