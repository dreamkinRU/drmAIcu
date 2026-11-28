import { useCallback, useEffect, useState } from 'react';
import { nowStr } from '../../utils/logHelpers';
import {
  PluginActivityEntry,
  PluginCatalogEntry,
  PluginConfirmation,
  PluginInfo,
  PluginPermissionRow,
} from '../../types';
import { fetchPluginPermissions } from '../../services/plugins';

type Section = 'installed' | 'catalog' | 'permissions' | 'activity' | 'diagnostics';

// PLUG-02 (R-017): read-only diagnostics-эндпоинт api/routes_plugins.py (self-check, health, манифесты)
interface PluginDiagnostics {
  api_version: string;
  self_check: {
    ok: boolean;
    checked_at?: string;
    checks: { name: string; ok: boolean; detail: string }[];
    status_counts?: Record<string, number>;
    manifests?: PluginManifestVersion[];
  };
  startup_self_check: { ok: boolean; checks: unknown[] } | null;
  health: { id: string; status: string; enabled?: boolean; last_error?: string; health_error?: string }[];
  manifests: PluginManifestVersion[];
}

interface PluginManifestVersion {
  id: string;
  registry_version: string;
  manifest_version: string | null;
  catalog_version: string | null;
  api_compatible: boolean;
  update_available: boolean;
  manifest_errors: string[];
}

interface PluginsTabProps {
  dataWarnings: { registry_persist_error?: string } | null;
  plugins: PluginInfo[];
  catalog: PluginCatalogEntry[];
  confirmations: PluginConfirmation[];
  activity: PluginActivityEntry[];
  loading: boolean;
  notice: { kind: 'ok' | 'err'; text: string } | null;
  setNotice: (n: { kind: 'ok' | 'err'; text: string } | null) => void;
  addLog: (entry: { time: string; level: 'info' | 'warn' | 'error' | 'success'; message: string; source: string }) => void;
  refresh: () => Promise<void>;
  install: (source: string) => Promise<boolean>;
  enable: (id: string) => Promise<boolean>;
  disable: (id: string) => Promise<boolean>;
  uninstall: (id: string) => Promise<boolean>;
  grantAll: (id: string, rows: { permission: string; granted: boolean }[]) => Promise<boolean>;
  decide: (cid: string, approve: boolean) => Promise<boolean>;
}

const STATUS_COLORS: Record<string, string> = {
  running: 'text-emerald-400',
  installed: 'text-blue-400',
  disabled: 'text-gray-400',
  loading: 'text-cyan-400',
  error: 'text-red-400',
  incompatible: 'text-orange-400',
  update_available: 'text-yellow-400',
};

const LEVEL_COLORS: Record<string, string> = {
  read: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
  write: 'bg-yellow-500/15 text-yellow-300 border-yellow-500/30',
  critical: 'bg-red-500/20 text-red-300 border-red-500/40',
};

const LEVEL_LABELS: Record<string, string> = {
  read: 'READ',
  write: 'WRITE',
  critical: 'CRITICAL',
};

const SECTIONS: { id: Section; label: string }[] = [
  { id: 'installed', label: 'Установленные' },
  { id: 'catalog', label: 'Каталог' },
  { id: 'permissions', label: 'Разрешения' },
  { id: 'activity', label: 'Активность' },
  { id: 'diagnostics', label: 'Диагностика' },
];

export default function PluginsTab(props: PluginsTabProps) {
  const { plugins, catalog, confirmations, activity, dataWarnings, loading, notice, setNotice: setNoticeRaw, addLog } = props;
  // Ошибки вкладки «Плагины» тоже попадают во вкладку «Логи» (addLog → POST /api/logs),
  // а не только в короткую плашку, которая могла затереться следующим действием.
  const setNotice = useCallback((n: { kind: 'ok' | 'err'; text: string } | null) => {
    if (n && n.kind === 'err') {
      addLog({ time: nowStr(), level: 'error', message: n.text, source: 'Плагины' });
    }
    setNoticeRaw(n);
  }, [addLog, setNoticeRaw]);
  const [section, setSection] = useState<Section>('installed');
  const [permissionRow, setPermissionRow] = useState<PluginPermissionRow | null>(null);
  const [selectedPlugin, setSelectedPlugin] = useState<string | null>(null);
  // PLUG-02 (R-017): диагностика плагинов — прямой read-only fetch (как и остальные tab'ы)
  const [diagnostics, setDiagnostics] = useState<PluginDiagnostics | null>(null);

  const loadDiagnostics = useCallback(async () => {
    try {
      const res = await fetch('/api/plugins/diagnostics');
      const j = await res.json();
      if (j?.success) setDiagnostics(j as PluginDiagnostics);
    } catch {
      /* диагностика недоступна — покажем пустое состояние */
    }
  }, []);

  useEffect(() => {
    if (section === 'permissions' && selectedPlugin) {
      fetchPluginPermissions(selectedPlugin).then(r => setPermissionRow(r));
    } else if (section !== 'permissions') {
      setPermissionRow(null);
    }
    if (section === 'diagnostics') {
      loadDiagnostics();
    }
  }, [section, selectedPlugin, loadDiagnostics]);
  return (
    <div className="space-y-4">
      {dataWarnings?.registry_persist_error && (
        <div className="rounded-lg bg-amber-500/10 border border-amber-500/50 p-3 text-xs text-amber-200 font-sans space-y-1">
          <div className="font-semibold">⚠ Деградация данных плагинов: файл состояния удерживается другой программой</div>
          <div className="text-amber-200/80 font-mono break-all">{dataWarnings.registry_persist_error}</div>
          <div className="text-amber-200/70">Плагины продолжают работать в памяти; настройки/разрешения не сохраняются на диск до устранения блокировки. Панель сохранит состояние автоматически, когда файл освободится.</div>
        </div>
      )}
      <div className="flex justify-between items-center flex-wrap gap-2">
        <h2 className="text-2xl font-bold">🔌 Плагины</h2>
        <div className="flex items-center gap-2 flex-wrap">
          {SECTIONS.map(s => (
            <button
              key={s.id}
              type="button"
              onClick={() => setSection(s.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all ${
                section === s.id
                  ? 'bg-cyan-500/15 border-cyan-400/70 text-cyan-300'
                  : 'bg-gray-800/50 border-gray-700/60 text-gray-300 hover:border-gray-600'
              }`}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>

      {notice && (
        <div
          className={`px-4 py-2.5 rounded-lg border text-sm ${
            notice.kind === 'ok'
              ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
              : 'bg-red-500/10 border-red-500/40 text-red-300'
          }`}
          onClick={() => setNotice(null)}        >
          {notice.text}
        </div>
      )}

      <ConfirmationsPanel confirmations={confirmations} decide={props.decide} />

      {loading ? (
        <div className="text-sm text-gray-500 py-8 text-center">Загрузка…</div>
      ) : section === 'installed' ? (
        <InstalledSection
          plugins={plugins}
          onEnable={props.enable}
          onDisable={props.disable}
          onUninstall={props.uninstall}
        />
      ) : section === 'catalog' ? (
        <CatalogSection catalog={catalog} onInstall={props.install} />
      ) : section === 'permissions' ? (
        <PermissionsSection
          plugins={plugins}
          selected={selectedPlugin}
          setSelected={setSelectedPlugin}
          row={permissionRow}
          onSave={props.grantAll}
        />
      ) : section === 'diagnostics' ? (
        <DiagnosticsSection diagnostics={diagnostics} onRefresh={loadDiagnostics} />
      ) : (
        <ActivitySection activity={activity} />
      )}
    </div>
  );
}

// PLUG-02 (R-017): self-check при старте, health, версионирование манифестов (read-only).
function DiagnosticsSection({
  diagnostics,
  onRefresh,
}: {
  diagnostics: PluginDiagnostics | null;
  onRefresh: () => void;
}) {
  if (!diagnostics) {
    return (
      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 text-sm text-gray-500">
        Диагностика недоступна.{' '}
        <button type="button" onClick={onRefresh} className="text-cyan-300 underline">
          Обновить
        </button>
      </div>
    );
  }
  const sc = diagnostics.self_check;
  const failedChecks = (sc?.checks || []).filter(c => !c.ok);
  const updates = (diagnostics.manifests || []).filter(m => m.update_available);
  const mismatches = (diagnostics.manifests || []).filter(
    m => m.manifest_version && m.manifest_version !== m.registry_version,
  );
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2">
          <span
            className={`px-2.5 py-1 rounded-lg text-xs font-bold border ${
              sc?.ok
                ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
                : 'bg-red-500/10 border-red-500/40 text-red-300'
            }`}
          >
            {sc?.ok ? '✅ self-check OK' : '⚠ self-check есть замечания'}
          </span>
          <span className="text-xs text-gray-500 font-mono">
            Plugin API v{diagnostics.api_version}
            {sc?.checked_at ? ` · ${sc.checked_at}` : ''}
          </span>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-gray-800/60 border border-gray-700 text-gray-300 hover:border-gray-600"
        >
          ⟳ Обновить
        </button>
      </div>

      {sc?.status_counts && Object.keys(sc.status_counts).length > 0 && (
        <div className="flex gap-2 flex-wrap text-[11px] font-mono">
          {Object.entries(sc.status_counts).map(([status, count]) => (
            <span key={status} className={`px-2 py-0.5 rounded border border-gray-700 ${STATUS_COLORS[status] || 'text-gray-400'}`}>
              {status}: {count}
            </span>
          ))}
        </div>
      )}

      {diagnostics.startup_self_check && (
        <div className="text-xs text-gray-500">
          Self-check при старте: {diagnostics.startup_self_check.ok ? 'OK' : '⚠ замечания'} (
          {Array.isArray(diagnostics.startup_self_check.checks) ? diagnostics.startup_self_check.checks.length : 0} проверок)
        </div>
      )}

      {failedChecks.length > 0 && (
        <div className="rounded-xl border border-red-500/40 bg-red-500/5 p-4 space-y-1">
          <div className="text-xs font-bold text-red-300 uppercase tracking-wider">Не пройдены проверки</div>
          {failedChecks.map(c => (
            <div key={c.name} className="text-xs font-mono text-red-200/90">
              {c.name} — {c.detail}
            </div>
          ))}
        </div>
      )}

      {updates.length > 0 && (
        <div className="rounded-xl border border-yellow-500/40 bg-yellow-500/5 p-4 space-y-1">
          <div className="text-xs font-bold text-yellow-300 uppercase tracking-wider">Доступно обновление из каталога</div>
          {updates.map(m => (
            <div key={m.id} className="text-xs font-mono text-yellow-200/90">
              {m.id}: установлена v{m.registry_version} → в каталоге v{m.catalog_version}
            </div>
          ))}
        </div>
      )}

      {mismatches.length > 0 && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/5 p-4 space-y-1">
          <div className="text-xs font-bold text-amber-300 uppercase tracking-wider">Версия манифеста на диске отличается от registry</div>
          {mismatches.map(m => (
            <div key={m.id} className="text-xs font-mono text-amber-200/90">
              {m.id}: registry v{m.registry_version} vs диск v{m.manifest_version}
            </div>
          ))}
        </div>
      )}

      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4">
        <h3 className="text-sm font-bold mb-2">Health плагинов</h3>
        {diagnostics.health.length === 0 ? (
          <div className="text-xs text-gray-500">Нет зарегистрированных плагинов.</div>
        ) : (
          <div className="space-y-1">
            {diagnostics.health.map(h => (
              <div key={h.id} className="flex items-center gap-2 text-xs font-mono">
                <span className={`font-bold uppercase ${STATUS_COLORS[h.status] || 'text-gray-400'}`}>{h.status}</span>
                <span className="text-gray-300">{h.id}</span>
                {h.last_error && <span className="text-red-400 truncate">{h.last_error}</span>}
                {h.health_error && <span className="text-red-400 truncate">{h.health_error}</span>}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4">
        <h3 className="text-sm font-bold mb-2">Версионирование манифестов</h3>
        {(diagnostics.manifests || []).length === 0 ? (
          <div className="text-xs text-gray-500">Нет манифестов.</div>
        ) : (
          <div className="space-y-1">
            {(diagnostics.manifests || []).map(m => (
              <div key={m.id} className="text-xs font-mono text-gray-300 flex gap-2 flex-wrap">
                <span className="text-white">{m.id}</span>
                <span>registry v{m.registry_version}</span>
                <span>диск v{m.manifest_version ?? '—'}</span>
                <span>каталог v{m.catalog_version ?? '—'}</span>
                <span className={m.api_compatible ? 'text-emerald-400' : 'text-orange-400'}>
                  api {m.api_compatible ? 'OK' : 'INCOMPATIBLE'}
                </span>
                {m.update_available && <span className="text-yellow-300">update_available</span>}
                {m.manifest_errors.map(e => (
                  <span key={e} className="text-red-400">{e}</span>
                ))}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ConfirmationsPanel({
  confirmations,
  decide,
}: {
  confirmations: PluginConfirmation[];
  decide: (cid: string, approve: boolean) => Promise<boolean>;
}) {
  if (confirmations.length === 0) return null;
  return (
    <div className="rounded-xl border border-yellow-500/40 bg-yellow-500/5 p-4 space-y-3">
      <h3 className="text-sm font-bold text-yellow-300 uppercase tracking-wider">
        ⚠ Требуют подтверждения
      </h3>
      {confirmations.map(c => (
        <div key={c.id} className="flex items-center justify-between gap-3 flex-wrap bg-gray-900/60 border border-gray-800 rounded-lg px-3 py-2">
          <div className="min-w-0">
            <div className="text-sm text-white font-mono truncate">
              {c.plugin} · {c.capability}
            </div>
            <div className="text-xs text-gray-500">
              {c.policy === 'critical' ? 'CRITICAL' : 'WRITE'} · параметры:{' '}
              <span className="font-mono">{JSON.stringify(c.params).slice(0, 120)}</span>
            </div>
          </div>
          <div className="flex gap-2 shrink-0">
            <button
              type="button"
              onClick={() => decide(c.id, true)}
              className="px-3 py-1.5 rounded-lg text-xs font-bold bg-yellow-500/20 border border-yellow-500/50 text-yellow-200 hover:bg-yellow-500/30"
            >
              Подтвердить
            </button>
            <button
              type="button"
              onClick={() => decide(c.id, false)}
              className="px-3 py-1.5 rounded-lg text-xs font-bold bg-gray-700/60 border border-gray-600 text-gray-300 hover:bg-gray-700"
            >
              Отклонить
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

function InstalledSection({
  plugins,
  onEnable,
  onDisable,
  onUninstall,
}: {
  plugins: PluginInfo[];
  onEnable: (id: string) => Promise<boolean>;
  onDisable: (id: string) => Promise<boolean>;
  onUninstall: (id: string) => Promise<boolean>;
}) {
  if (plugins.length === 0) {
    return (
      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 text-sm text-gray-500">
        Установленных плагинов нет. Раздел «Каталог» — доступные интеграции.
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {plugins.map(p => (
        <div key={p.id} className="rounded-xl border border-gray-800 bg-gray-900/50 p-4">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="font-bold text-white">{p.name}</span>
                <span className="text-xs text-gray-500 font-mono">v{p.version}</span>
                <span className={`text-xs font-bold uppercase ${STATUS_COLORS[p.status] || 'text-gray-400'}`}>
                  {p.status}
                </span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-gray-800 border border-gray-700 text-gray-400">
                  {p.source === 'builtin' ? 'встроенный' : 'установлен'}
                </span>
                <span
                  title={p.execution_mode === 'isolated_process' ? 'Отдельный процесс; это не полноценная OS-песочница' : 'Доверенный встроенный код выполняется в процессе drmAIcu'}
                  className="text-[10px] px-1.5 py-0.5 rounded bg-gray-800 border border-gray-700 text-gray-400"
                >
                  {p.execution_mode === 'isolated_process' ? 'отдельный процесс' : 'доверенный код'}
                </span>
              </div>
              <p className="text-xs text-gray-500 mt-1">{p.description}</p>
              {p.last_error && <p className="text-xs text-red-400 mt-1">⚠ {p.last_error}</p>}
              {p.capabilities && p.capabilities.length > 0 && (
                <p className="text-[11px] text-gray-600 mt-1">
                  операций: {p.capabilities.length} · API {p.api_version}
                </p>
              )}
            </div>
            <div className="flex gap-2 shrink-0">
              {p.status === 'running' ? (
                <button
                  type="button"
                  onClick={() => onDisable(p.id)}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-yellow-500/15 border border-yellow-500/40 text-yellow-300 hover:bg-yellow-500/25"
                >
                  Отключить
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => onEnable(p.id)}
                  disabled={p.status === 'incompatible'}
                  className="px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-40"
                >
                  Запустить
                </button>
              )}
              <button
                type="button"
                onClick={() => onUninstall(p.id)}
                className="px-3 py-1.5 rounded-lg text-xs font-bold bg-red-500/10 border border-red-500/40 text-red-300 hover:bg-red-500/20"
              >
                Удалить
              </button>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

function CatalogSection({
  catalog,
  onInstall,
}: {
  catalog: PluginCatalogEntry[];
  onInstall: (source: string) => Promise<boolean>;
}) {
  if (catalog.length === 0) {
    return (
      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 text-sm text-gray-500">
        Встроенный каталог пуст.
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {catalog.map(entry => {
        const m = entry.manifest;
        if (!m || !entry.available) {
          return (
            <div key={entry.errors.join('|')} className="rounded-xl border border-red-500/30 bg-red-500/5 p-4 text-xs text-red-300">
              Некорректный плагин в каталоге: {entry.errors.join('; ')}
            </div>
          );
        }
        const installed = Boolean(entry.installed);
        return (
          <div key={m.id} className="rounded-xl border border-gray-800 bg-gray-900/50 p-4">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-bold text-white">{m.name}</span>
                  <span className="text-xs text-gray-500 font-mono">v{m.version}</span>
                  {!entry.compatible && (
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-orange-500/15 border border-orange-500/40 text-orange-300 font-bold">
                      несовместим с Plugin API {m.api_version}
                    </span>
                  )}
                  {installed && (
                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-blue-500/15 border border-blue-500/40 text-blue-300 font-bold">
                      установлен
                    </span>
                  )}
                </div>
                <p className="text-xs text-gray-500 mt-1">{m.description}</p>
                <div className="flex gap-1.5 mt-2 flex-wrap">
                  {(entry.permissions || []).map(pp => (
                    <span
                      key={pp.permission}
                      className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${LEVEL_COLORS[pp.level] || ''}`}
                      title={`Уровень: ${LEVEL_LABELS[pp.level] || pp.level}`}
                    >
                      {pp.permission}
                    </span>
                  ))}
                </div>
              </div>
              <button
                type="button"
                disabled={installed || !entry.compatible}
                onClick={() => onInstall(`builtin:${m.id}`)}
                className="px-3 py-1.5 rounded-lg text-xs font-bold bg-cyan-500/15 border border-cyan-500/40 text-cyan-300 hover:bg-cyan-500/25 disabled:opacity-40 shrink-0"
              >
                {installed ? 'Установлен' : 'Установить'}
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function PermissionsSection({
  plugins,
  selected,
  setSelected,
  row,
  onSave,
}: {
  plugins: PluginInfo[];
  selected: string | null;
  setSelected: (id: string) => void;
  row: PluginPermissionRow | null;
  onSave: (id: string, rows: { permission: string; granted: boolean }[]) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (row) {
      const d: Record<string, boolean> = {};
      row.permissions.forEach(p => (d[p.permission] = p.granted));
      setDraft(d);
    }
  }, [row]);

  // Клик по бейджу = сразу PUT на бэкенд (раньше менялся только локальный draft,
  // и после обновления страницы сбрасывался, если не нажать «Сохранить разрешения»).
  const togglePermission = async (permission: string) => {
    if (!row || saving) return;
    const next = { ...draft, [permission]: !draft[permission] };
    setDraft(next);
    setSaving(true);
    try {
      await onSave(
        row.plugin,
        row.permissions.map(pp => ({ permission: pp.permission, granted: Boolean(next[pp.permission]) })),
      );
    } finally {
      setSaving(false);
    }
  };

  if (plugins.length === 0) {
    return (
      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 text-sm text-gray-500">
        Нет установленных плагинов.
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <div className="flex gap-2 flex-wrap">
        {plugins.map(p => (
          <button
            key={p.id}
            type="button"
            onClick={() => setSelected(p.id)}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
              selected === p.id
                ? 'bg-cyan-500/15 border-cyan-400/70 text-cyan-300'
                : 'bg-gray-800/50 border-gray-700/60 text-gray-300'
            }`}
          >
            {p.name}
          </button>
        ))}
      </div>
      {row && selected === row.plugin && (
        <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 space-y-2">
          {row.permissions.map(p => (
            <div key={p.permission} className="flex items-center justify-between gap-3 py-1.5 border-b border-gray-800/40 last:border-0">
              <div className="flex items-center gap-2 min-w-0">
                <span className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${LEVEL_COLORS[p.level]}`}>
                  {LEVEL_LABELS[p.level] || p.level.toUpperCase()}
                </span>
                <span className="text-sm text-gray-300 font-mono truncate">{p.permission}</span>
              </div>
              <button
                type="button"
                disabled={!row}
                onClick={() => togglePermission(p.permission)}
                title="Клик — переключить и сохранить сразу"
                className={`px-3 py-1 rounded-lg text-xs font-bold border transition-all ${
                  saving
                    ? 'opacity-60 cursor-wait'
                    : draft[p.permission]
                    ? 'bg-emerald-500/20 border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/30'
                    : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'
                }`}
              >
                {draft[p.permission] ? 'выдано' : 'нет'}
              </button>
            </div>
          ))}
          <p className="text-xs text-gray-500 pt-1">
            Изменение сохраняется на бэкенде сразу при клике по бейджу «выдано/нет».
          </p>
        </div>
      )}
    </div>
  );
}

function ActivitySection({ activity }: { activity: PluginActivityEntry[] }) {
  if (activity.length === 0) {
    return (
      <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-6 text-sm text-gray-500">
        Журнал активности пуст.
      </div>
    );
  }
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 p-4 max-h-[70vh] overflow-y-auto">
      {activity.map((e, i) => (
        <div key={`${e.ts}-${i}`} className="flex items-start gap-3 py-2 font-mono text-sm border-b border-gray-800/30 last:border-0">
          <span className="text-gray-600 shrink-0">[{e.ts}]</span>
          <span
            className={
              e.level === 'error'
                ? 'text-red-400'
                : e.level === 'warn'
                ? 'text-yellow-400'
                : e.level === 'action'
                ? 'text-cyan-400'
                : 'text-blue-400'
            }
          >
            {e.level === 'error' ? '✕' : e.level === 'warn' ? '⚠' : e.level === 'action' ? '▶' : 'ℹ'}
          </span>
          <div className="min-w-0">
            <span className="text-gray-300">
              {e.plugin ? `[${e.plugin}] ` : ''}
              {e.event}
            </span>
            {e.details && (
              <p className="text-xs text-gray-600 mt-0.5 break-all">{JSON.stringify(e.details)}</p>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
