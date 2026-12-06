import { useCallback, useEffect, useState } from 'react';
import type {
  ScreenUiaActionResponse,
  ScreenUiaActionsStatusResponse,
  ScreenUiaResolution,
  ScreenUiaResolveResponse,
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

type UiaActionKind = 'click' | 'double_click' | 'type' | 'hotkey';

function chip(ok: boolean, label: string) {
  return (
    <span
      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold border ${
        ok ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300' : 'bg-gray-800 border-gray-700 text-gray-400'
      }`}
    >
      {ok ? '●' : '○'} {label}
    </span>
  );
}

// lane22 SCREEN-UIA2 (issue #147): R-087 — UIA-first действия (клик/ввод/hotkeys), vision-fallback.
// Резолв: vision-index (R-086) → UIA element (Invoke/Value) → координаты. Все действия — через capability/confirm.
export default function ScreenUiaActionsPanel() {
  const [status, setStatus] = useState<ScreenUiaActionsStatusResponse | null>(null);
  const [target, setTarget] = useState('Сохранить');
  const [action, setAction] = useState<UiaActionKind>('click');
  const [text, setText] = useState('');
  const [keys, setKeys] = useState('ctrl,s');
  const [token, setToken] = useState('');
  const [dryRun, setDryRun] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [resolution, setResolution] = useState<ScreenUiaResolution | null>(null);
  const [lastResult, setLastResult] = useState<ScreenUiaActionResponse | null>(null);

  const refresh = useCallback(async () => {
    const s = await getJson<ScreenUiaActionsStatusResponse>('/api/screen-auto/uia/actions');
    if (s) setStatus(s);
  }, []);

  const prefs = usePrefs();
  usePoll(() => { void refresh(); }, prefs.panelsPollSec * 1000);

  // dry-run резолв цели без ввода и без confirmation (origin-guard на бэкенде)
  const runResolve = async () => {
    const q = target.trim();
    if (!q) return;
    setBusy(true);
    setNotice(null);
    try {
      const r = await postJson<ScreenUiaResolveResponse>('/api/screen-auto/uia/resolve', { target: q, monitor: 0 });
      if (r && r.success && r.resolution) {
        setResolution(r.resolution);
      } else {
        setResolution(null);
        setNotice((r && (r.code || r.error)) || 'цель не найдена (UIA недоступен и нет совпадения в vision-индексе)');
      }
    } finally {
      setBusy(false);
    }
  };

  // действие через Gateway: screen.uia.<action> (WRITE → confirmation_required → token)
  const runAction = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const params: Record<string, unknown> = { target: target.trim() || undefined, dry_run: dryRun || undefined };
      if (action === 'type') params.text = text;
      if (action === 'hotkey') params.keys = keys.split(',').map((s) => s.trim()).filter(Boolean);
      const r = await postJson<ScreenUiaActionResponse>('/api/screen-auto/uia/action', {
        action,
        params,
        confirmation_token: token.trim() || undefined,
      });
      if (!r) {
        setNotice('нет ответа от API');
      } else if (r.status === 'confirmation_required') {
        const conf = r.confirmation as { id?: string } | undefined;
        setNotice(`Требуется подтверждение (${r.permission || 'WRITE'}) — confirmation id: ${conf?.id || '?'}. Введите token и нажмите «Выполнить» ещё раз.`);
      } else {
        setLastResult(r);
        if (r.success) {
          setResolution(r.resolution ?? null);
          setNotice(null);
        } else {
          setNotice(r.error || r.code || 'ошибка выполнения');
        }
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-3 space-y-2">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="text-xs font-semibold text-gray-400 uppercase">
          UIA-first действия (R-087 · vision-index → UIA → coords)
          {status && (
            <span className="ml-2 normal-case font-mono text-gray-500">
              rate {status.rate.recent}/{status.rate.max_per_minute}/min · index {status.index_available ? 'есть' : 'пуст'} · abort {status.abort_set ? 'да' : 'нет'}
            </span>
          )}
        </div>
        <div className="flex gap-1.5 flex-wrap">
          {status && Object.entries(status.backends).map(([k, v]) => (
            <span key={k}>{chip(v.available, k)}</span>
          ))}
        </div>
      </div>

      {notice && (
        <div className="px-3 py-2 rounded-lg bg-amber-500/10 border border-amber-500/40 text-amber-300 text-xs">{notice}</div>
      )}

      <div className="flex gap-2 flex-wrap items-center">
        <input
          value={target}
          onChange={(e) => setTarget(e.target.value)}
          className="flex-1 min-w-[180px] bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
          placeholder="target: подпись элемента (label из vision-индекса / UIA Name)..."
        />
        <select
          value={action}
          onChange={(e) => setAction(e.target.value as UiaActionKind)}
          className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
        >
          <option value="click">click</option>
          <option value="double_click">double_click</option>
          <option value="type">type (ввод текста)</option>
          <option value="hotkey">hotkey</option>
        </select>
        {action === 'type' && (
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            type="password"
            className="flex-1 min-w-[140px] bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100"
            placeholder="текст (не попадёт в журнал)..."
          />
        )}
        {action === 'hotkey' && (
          <input
            value={keys}
            onChange={(e) => setKeys(e.target.value)}
            className="w-32 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100 font-mono"
            placeholder="ctrl,s"
            title="клавиши через запятую (allowlist)"
          />
        )}
        <label className="flex items-center gap-1 text-[11px] text-gray-400">
          <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
          dry-run
        </label>
        <button
          onClick={() => void runResolve()}
          disabled={busy || !target.trim()}
          title="Dry-run: резолв target (UIA-first → vision-fallback), без ввода и без confirmation"
          className="px-3 py-1.5 rounded-lg bg-gray-700 hover:bg-gray-600 text-gray-200 text-xs font-semibold disabled:opacity-50"
        >
          Разрешить (dry-run)
        </button>
        <button
          onClick={() => void runAction()}
          disabled={busy || !target.trim() || (action === 'type' && !text) || (action === 'hotkey' && !keys.trim())}
          title="Выполнить через capability screen.uia.<action> (WRITE → подтверждение token)"
          className="px-3 py-1.5 rounded-lg bg-rose-600/80 hover:bg-rose-500 text-white text-xs font-semibold disabled:opacity-50"
        >
          {busy ? '…' : 'Выполнить'}
        </button>
      </div>

      <div className="flex gap-2 items-center">
        <input
          value={token}
          onChange={(e) => setToken(e.target.value)}
          className="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-100 font-mono"
          placeholder="confirmation token (после подтверждения WRITE)..."
        />
      </div>

      {resolution && (
        <div className="text-[11px] text-gray-300 font-mono">
          backend={resolution.backend} · point={resolution.point ? resolution.point.join(',') : '—'}
          {resolution.element && (
            <> · element «{resolution.element.name}» ({resolution.element.automation_id || '—'}, {resolution.element.class_name || '—'}) score={resolution.score ?? '—'}</>
          )}
          {resolution.code && <> · code={resolution.code}</>}
        </div>
      )}
      {lastResult && lastResult.success && (
        <div className="text-[11px] text-emerald-300/90 font-mono">
          {lastResult.action} → {lastResult.backend} {lastResult.dry_run ? '(dry-run)' : ''}
          {lastResult.point ? ` @ ${lastResult.point.join(',')}` : ''}
          {lastResult.plan ? ` · plan: ${JSON.stringify(lastResult.plan)}` : ''}
          {typeof lastResult.elapsed_ms === 'number' ? ` · ${lastResult.elapsed_ms} мс` : ''}
        </div>
      )}
    </div>
  );
}
