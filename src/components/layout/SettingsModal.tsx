import { useEffect, useState } from 'react';
import Modal from '../ui/Modal';
import { t } from '../../i18n';
import { usePrefs, updatePrefs, type Lang, type Theme, type ViewMode, type UiBlocks } from '../../utils/prefs';

interface SettingsModalProps {
  open: boolean;
  onClose: () => void;
}

const BLOCK_KEYS: (keyof UiBlocks)[] = [
  'rail', 'headerDisks', 'headerBell', 'headerVersion', 'headerUpdate', 'footerMetrics', 'footerStatus',
];

function RadioRow({ label, options, value, onChange }: {
  label: string;
  options: { value: string; label: string }[];
  value: string;
  onChange: (value: never) => void;
}) {
  return (
    <div>
      <div className="text-xs font-bold text-gray-400 uppercase tracking-wider mb-1.5">{label}</div>
      <div className="flex flex-wrap gap-1.5">
        {options.map(opt => (
          <button
            key={opt.value}
            type="button"
            onClick={() => onChange(opt.value as never)}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-colors ${
              value === opt.value
                ? 'bg-cyan-500/15 border-cyan-400/70 text-cyan-300'
                : 'bg-gray-800/60 border-gray-700 text-gray-300 hover:border-gray-500'
            }`}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </div>
  );
}

function NumberSetting({ label, hint, value, min, max, onCommit }: {
  label: string;
  hint?: string;
  value: number;
  min: number;
  max: number;
  onCommit: (value: number) => void;
}) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => { setDraft(String(value)); }, [value]);
  return (
    <div>
      <div className="text-xs font-bold text-gray-400 uppercase tracking-wider mb-1.5">{label}</div>
      <div className="flex items-center gap-2">
        <input
          type="number"
          min={min}
          max={max}
          value={draft}
          onChange={e => setDraft(e.target.value)}
          onBlur={() => {
            const n = Number(draft);
            if (Number.isFinite(n) && n >= min && n <= max && n !== value) onCommit(n);
            else setDraft(String(value));
          }}
          onKeyDown={e => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
          className="w-24 bg-gray-800/60 border border-gray-700 rounded-lg px-2.5 py-1.5 text-xs text-gray-200 outline-none focus:border-cyan-500/60"
        />
        <span className="text-xs text-gray-500">с</span>
      </div>
      {hint && <p className="text-[11px] text-gray-600 mt-1">{hint}</p>}
    </div>
  );
}

export default function SettingsModal({ open, onClose }: SettingsModalProps) {
  const prefs = usePrefs();
  const [mergedPrCacheSec, setMergedPrCacheSec] = useState(30);
  const [timersSaved, setTimersSaved] = useState(false);
  useEffect(() => {
    if (!open) return;
    setTimersSaved(false);
    fetch('/api/updates/settings', { cache: 'no-store' })
      .then(r => (r.ok ? r.json() : null))
      .then(data => {
        const v = Number(data?.settings?.merged_pr_cache_sec);
        if (Number.isFinite(v)) setMergedPrCacheSec(v);
      })
      .catch(() => { /* backend недоступен — оставляем дефолт */ });
  }, [open]);
  const commitMergedPrCache = (sec: number) => {
    setMergedPrCacheSec(sec);
    fetch('/api/updates/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ settings: { merged_pr_cache_sec: sec } }),
    })
      .then(r => (r.ok ? r.json() : null))
      .then(data => {
        const v = Number(data?.settings?.merged_pr_cache_sec);
        if (Number.isFinite(v)) setMergedPrCacheSec(v);
        setTimersSaved(true);
        window.setTimeout(() => setTimersSaved(false), 2500);
      })
      .catch(() => { /* тихо: значение применится при следующем успешном запросе */ });
  };
  return (
    <Modal isOpen={open} onClose={onClose} title={t('settings.title')} maxWidth="max-w-lg">
      <div className="space-y-5 text-sm">
        <p className="text-xs text-gray-500">{t('settings.appearanceOnly')}</p>

        <RadioRow
          label={t('settings.language')}
          value={prefs.language}
          onChange={(v: Lang) => updatePrefs({ language: v })}
          options={[
            { value: 'ru', label: 'Русский' },
            { value: 'en', label: 'English' },
          ]}
        />
        <p className="text-[11px] text-gray-600 -mt-3">{t('settings.languageHint')}</p>

        <RadioRow
          label={t('settings.theme')}
          value={prefs.theme}
          onChange={(v: Theme) => updatePrefs({ theme: v })}
          options={[
            { value: 'dark', label: `🌙 ${t('settings.themeDark')}` },
            { value: 'light', label: `☀️ ${t('settings.themeLight')}` },
          ]}
        />

        <RadioRow
          label={t('settings.view')}
          value={prefs.view}
          onChange={(v: ViewMode) => updatePrefs({ view: v })}
          options={[
            { value: 'comfort', label: t('settings.viewComfort') },
            { value: 'compact', label: t('settings.viewCompact') },
          ]}
        />

        <div>
          <div className="text-xs font-bold text-gray-400 uppercase tracking-wider mb-1.5">{t('settings.blocks')}</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
            {BLOCK_KEYS.map(key => (
              <label key={key} className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-gray-800 bg-gray-800/40 hover:border-gray-600 cursor-pointer">
                <input
                  type="checkbox"
                  checked={prefs.blocks[key]}
                  onChange={e => updatePrefs({ blocks: { [key]: e.target.checked } })}
                  className="accent-cyan-400"
                />
                <span className="text-xs text-gray-300">{t('block.' + key)}</span>
              </label>
            ))}
          </div>
        </div>

        <label className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-gray-800 bg-gray-800/40 cursor-pointer w-fit">
          <input
            type="checkbox"
            checked={prefs.railCollapsed}
            onChange={e => updatePrefs({ railCollapsed: e.target.checked })}
            className="accent-cyan-400"
          />
          <span className="text-xs text-gray-300">{t('settings.railCollapsed')}</span>
        </label>

        <div className="border-t border-gray-800 pt-4 space-y-3">
          <div>
            <div className="text-xs font-bold text-gray-400 uppercase tracking-wider mb-1.5">{t('settings.timers')}</div>
            <p className="text-[11px] text-gray-600 mb-2">{t('settings.timersHint')}</p>
            <div className="flex flex-wrap gap-4">
              <NumberSetting
                label={t('settings.overviewPollTimeoutSec')}
                value={prefs.updatesOverviewPollTimeoutSec}
                min={3}
                max={60}
                onCommit={v => updatePrefs({ updatesOverviewPollTimeoutSec: v })}
              />
              <NumberSetting label={t('settings.updatesPollActiveSec')} value={prefs.updatesPollActiveSec} min={3} max={60} onCommit={v => updatePrefs({ updatesPollActiveSec: v })} />
              <NumberSetting label={t('settings.updatesPollIdleSec')} value={prefs.updatesPollIdleSec} min={10} max={300} onCommit={v => updatePrefs({ updatesPollIdleSec: v })} />
              <NumberSetting label={t('settings.updatesLocalPollSec')} value={prefs.updatesLocalPollSec} min={0} max={300} onCommit={v => updatePrefs({ updatesLocalPollSec: v })} />
              <NumberSetting label={t('settings.versionsFetchTimeoutSec')} value={prefs.versionsFetchTimeoutSec} min={3} max={60} onCommit={v => updatePrefs({ versionsFetchTimeoutSec: v })} />
              <NumberSetting label={t('settings.restartWaitTimeoutSec')} value={prefs.restartWaitTimeoutSec} min={60} max={900} onCommit={v => updatePrefs({ restartWaitTimeoutSec: v })} />
              <NumberSetting label={t('settings.resourcesPollSec')} value={prefs.resourcesPollSec} min={5} max={300} onCommit={v => updatePrefs({ resourcesPollSec: v })} />
              <NumberSetting label={t('settings.logsPollSec')} value={prefs.logsPollSec} min={5} max={300} onCommit={v => updatePrefs({ logsPollSec: v })} />
              <NumberSetting label={t('settings.otpPollSec')} value={prefs.otpPollSec} min={5} max={300} onCommit={v => updatePrefs({ otpPollSec: v })} />
              <NumberSetting label={t('settings.modelsPollSec')} value={prefs.modelsPollSec} min={5} max={300} onCommit={v => updatePrefs({ modelsPollSec: v })} />
              <NumberSetting label={t('settings.providersPollSec')} value={prefs.providersPollSec} min={5} max={300} onCommit={v => updatePrefs({ providersPollSec: v })} />
              <NumberSetting label={t('settings.agentsPollSec')} value={prefs.agentsPollSec} min={5} max={300} onCommit={v => updatePrefs({ agentsPollSec: v })} />
              <NumberSetting label={t('settings.panelsPollSec')} value={prefs.panelsPollSec} min={5} max={300} onCommit={v => updatePrefs({ panelsPollSec: v })} />
              <NumberSetting label={t('settings.logsTailLines')} value={prefs.logsTailLines} min={50} max={2000} onCommit={v => updatePrefs({ logsTailLines: v })} />
              <NumberSetting label={t('settings.pluginsPollSec')} value={prefs.pluginsPollSec} min={5} max={300} onCommit={v => updatePrefs({ pluginsPollSec: v })} />
              <NumberSetting label={t('settings.ollamaPollSec')} value={prefs.ollamaPollSec} min={5} max={300} onCommit={v => updatePrefs({ ollamaPollSec: v })} />
              <NumberSetting label={t('settings.modelsPollSec')} value={prefs.modelsPollSec} min={5} max={300} onCommit={v => updatePrefs({ modelsPollSec: v })} />
              <NumberSetting label={t('settings.domainStatusPollSec')} value={prefs.domainStatusPollSec} min={5} max={300} onCommit={v => updatePrefs({ domainStatusPollSec: v })} />
              <NumberSetting label={t('settings.obsSummaryPollSec')} value={prefs.obsSummaryPollSec} min={5} max={300} onCommit={v => updatePrefs({ obsSummaryPollSec: v })} />
              <NumberSetting
                label={t('settings.mergedPrCacheSec')}
                value={mergedPrCacheSec}
                min={5}
                max={600}
                onCommit={commitMergedPrCache}
              />
            </div>
            {timersSaved && <p className="text-[11px] text-emerald-300 mt-1.5">{t('settings.saved')}</p>}
          </div>

          <div>
            <div className="text-xs font-bold text-gray-400 uppercase tracking-wider mb-1.5">{t('settings.skins')}</div>
            <p className="text-[11px] text-gray-600 mb-2">{t('settings.skinsHint')}</p>
            <div className="flex flex-wrap gap-4">
              {(
                [
                  { key: 'cards' as const, labelKey: 'settings.skins.cards' as const, options: [['row3', 'skin.row3'], ['stats', 'skin.stats'], ['split', 'skin.split']] as const },
                  { key: 'branches' as const, labelKey: 'settings.skins.branches' as const, options: [['table', 'skin.table'], ['cards', 'skin.cards'], ['compact', 'skin.compact']] as const },
                  { key: 'processes' as const, labelKey: 'settings.skins.processes' as const, options: [['accordion', 'skin.accordion'], ['table', 'skin.table'], ['chips', 'skin.chips']] as const },
                ]
              ).map(({ key, labelKey, options }) => (
                <label key={key} className="flex flex-col gap-1">
                  <span className="text-[11px] text-gray-400">{t(labelKey)}</span>
                  <select
                    data-testid={`settings-skin-${key}`}
                    value={prefs.skins[key]}
                    onChange={e => updatePrefs({ skins: { ...prefs.skins, [key]: e.target.value } as typeof prefs.skins })}
                    className="bg-gray-800 border border-gray-700 rounded px-2 py-1 text-xs text-gray-200"
                  >
                    {options.map(([v, k]) => <option key={v} value={v}>{t(k)}</option>)}
                  </select>
                </label>
              ))}
            </div>
          </div>

          <div>
            <div className="text-xs font-bold text-gray-400 uppercase tracking-wider mb-1.5">{t('settings.visibility')}</div>
            <p className="text-[11px] text-gray-600 mb-2">{t('settings.visibilityHint')}</p>
            <label className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-gray-800 bg-gray-800/40 cursor-pointer w-fit mb-2">
              <input
                type="checkbox"
                data-testid="settings-editmode"
                checked={prefs.editMode}
                onChange={e => updatePrefs({ editMode: e.target.checked })}
                className="accent-amber-400"
              />
              <span className="text-xs text-gray-300">{t('settings.editMode')}</span>
            </label>
            <p className="text-[11px] text-gray-600 mb-2">{t('settings.editModeHint')}</p>
            <div className="space-y-3">
              <div>
                <div className="text-[11px] font-bold text-gray-500 mb-1">{t('vis.group.header')}</div>
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  {(
                    [
                      ['version', 'headerVersion', 'vis.header.version'],
                      ['disks', 'headerDisks', 'vis.header.disks'],
                      ['bell', 'headerBell', 'vis.header.bell'],
                      ['update', 'headerUpdate', 'vis.header.update'],
                    ] as const
                  ).map(([key, blockKey, labelKey]) => (
                    <label key={key} className="flex items-center gap-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        data-testid={`vis-header-${key}`}
                        checked={prefs.blocks[blockKey]}
                        onChange={e => updatePrefs({ blocks: { ...prefs.blocks, [blockKey]: e.target.checked } })}
                        className="accent-cyan-400"
                      />
                      <span className="text-xs text-gray-300">{t(labelKey)}</span>
                    </label>
                  ))}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-bold text-gray-500 mb-1">{t('vis.group.footer')}</div>
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  {(Object.keys(prefs.visibility.footer) as Array<keyof typeof prefs.visibility.footer>).map(key => (
                    <label key={key} className="flex items-center gap-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        data-testid={`vis-footer-${key}`}
                        checked={prefs.visibility.footer[key]}
                        onChange={e => updatePrefs({ visibility: { footer: { ...prefs.visibility.footer, [key]: e.target.checked } } })}
                        className="accent-cyan-400"
                      />
                      <span className="text-xs text-gray-300">{t(`vis.footer.${key}` as 'vis.footer.ram')}</span>
                    </label>
                  ))}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-bold text-gray-500 mb-1">{t('vis.group.master')}</div>
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  {(Object.keys(prefs.visibility.master) as Array<keyof typeof prefs.visibility.master>).map(key => (
                    <label key={key} className="flex items-center gap-1.5 cursor-pointer">
                      <input
                        type="checkbox"
                        data-testid={`vis-master-${key}`}
                        checked={prefs.visibility.master[key]}
                        onChange={e => updatePrefs({ visibility: { master: { ...prefs.visibility.master, [key]: e.target.checked } } })}
                        className="accent-cyan-400"
                      />
                      <span className="text-xs text-gray-300">{t(`vis.master.${key}` as 'vis.master.commits')}</span>
                    </label>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Modal>
  );
}
