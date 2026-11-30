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

export default function SettingsModal({ open, onClose }: SettingsModalProps) {
  const prefs = usePrefs();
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
      </div>
    </Modal>
  );
}
