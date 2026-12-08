import { useCallback, useEffect, useRef, useState } from 'react';
import type { OpenPr, TabId } from '../../types';
import Tooltip from '../ui/Tooltip';
import WarningIcon from '../ui/WarningIcon';
import PrivacyBadge from './PrivacyBadge';
import OtpBadge from './OtpBadge';
import MicBadge from './MicBadge';
import OtpRequestsPopover from './OtpRequestsPopover';
import { usePoll } from '../../utils/poll';
import { t } from '../../i18n';
import { fetchOtpPending, type OtpPendingDiag, type OtpPendingEntry } from '../../services/api';
import { usePrefs, updatePrefs } from '../../utils/prefs';
import EditWrap from '../ui/EditWrap';
import WaveStatus from './WaveStatus';
import RunMetrics from './RunMetrics';
import { useSystemResources } from '../../hooks/useSystemResources';

interface HeaderProps {
  activeTab: TabId;
  version: string | null;
  remoteVersion: string | null;
  remotePr?: number | null;
  openPrs: OpenPr[];
  updateAvailable: boolean;
  frontendStale: boolean;
  onRebuildFrontend: () => void;
  rebuildingFrontend: boolean;
  rebuildResult: { success: boolean; rebuilt?: boolean; error?: string } | null;
  onSkipVersion: (v: string) => void;
  actionsCount: number;
  incomingBusy: boolean;
  applyingPatch: boolean;
  lastCheckAt: number | null;
  checkIntervalMs: number;
  setActiveTab: (tab: TabId) => void;
  onIncomingUpdate: () => void;
}

function BorderArc({ frac }: { frac: number }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" className="absolute inset-0 w-full h-full pointer-events-none">
      <rect x="1" y="1" width="22" height="22" rx="6" stroke="#0d9488" strokeWidth="2" />
      <rect
        x="1" y="1" width="22" height="22" rx="6" stroke="#34d399" strokeWidth="2" strokeLinecap="round"
        pathLength={100} strokeDasharray={`${Math.round(frac * 100)} 100`}
      />
    </svg>
  );
}

function PillContour({ frac }: { frac: number }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none" fill="none" className="absolute -inset-[3px] w-[calc(100%+6px)] h-[calc(100%+6px)] pointer-events-none">
      <rect x="1.5" y="1.5" width="97" height="97" rx="10" stroke="#b45309" strokeWidth="2" vectorEffect="non-scaling-stroke" opacity="0.55" />
      <rect
        x="1.5" y="1.5" width="97" height="97" rx="10" stroke="#fbbf24" strokeWidth="2" vectorEffect="non-scaling-stroke"
        pathLength={100} strokeDasharray={`${Math.round(frac * 100)} 100`}
      />
    </svg>
  );
}

function DiskCluster() {
  const prefs = usePrefs();
  const { data } = useSystemResources();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  if (!prefs.blocks.headerDisks) return null;
  const disks = data?.disks ?? [];
  const minFree = disks.length > 0 ? Math.min(...disks.map(d => Math.max(0, 100 - d.percent))) : null;

  return (
    <div className="relative" ref={ref}>
      <Tooltip text={t('shell.disks')} position="bottom">
        <button
          type="button"
          onClick={() => setOpen(o => !o)}
          className="flex items-center gap-1.5 h-6 px-2 rounded-md border border-gray-700 bg-gray-800/70 text-[10px] font-mono text-gray-300 hover:border-gray-500"
          aria-expanded={open}
        >
          <span aria-hidden="true">💽</span>
          <span>{t('shell.disks')} {disks.length}</span>
          {minFree !== null && <span className="text-gray-500">· {t('shell.minFree')} {Math.round(minFree)}%</span>}
        </button>
      </Tooltip>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-64 rounded-lg border border-gray-700 bg-gray-900 shadow-2xl p-2 z-[100] space-y-1.5">
          {disks.length === 0 && <div className="text-[10px] text-gray-500 px-1">—</div>}
          {disks.map(d => (
            <div key={d.device + d.mountpoint}>
              <div className="flex justify-between text-[10px] font-mono text-gray-400 px-0.5">
                <span className="text-gray-300">{t('shell.disks')} {d.device}</span>
                <span>{d.percent.toFixed(0)}% · {d.used_gb.toFixed(0)}/{d.total_gb.toFixed(0)} ГБ</span>
              </div>
              <div className="h-1.5 rounded bg-gray-800 overflow-hidden">
                <div
                  className={`h-full ${d.percent >= 85 ? 'bg-red-500' : d.percent >= 70 ? 'bg-amber-500' : 'bg-sky-400'}`}
                  style={{ width: `${Math.min(100, d.percent)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function Header(props: HeaderProps) {
  const {
    activeTab, version, remoteVersion, remotePr, openPrs, updateAvailable, frontendStale, onRebuildFrontend, rebuildingFrontend, rebuildResult, onSkipVersion, actionsCount,
    incomingBusy, applyingPatch, lastCheckAt, checkIntervalMs, setActiveTab, onIncomingUpdate,
  } = props;
  const prefs = usePrefs();
  const tabLabel = t('tab.' + activeTab);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);  // было 200ms: лишние перерендеры шапки ради дуги
    return () => window.clearInterval(id);
  }, []);
  const [otpPending, setOtpPending] = useState<OtpPendingEntry[]>([]);
  const [otpDiag, setOtpDiag] = useState<OtpPendingDiag | null>(null);
  const otpPendingCount = otpPending.filter(p => !p.expired && !p.merged).length;
  const loadOtpPending = useCallback(async () => {
    const { entries, diag } = await fetchOtpPending();
    // Не очищаем список при ошибке опроса (diag null или listed=false): иначе запросы «исчезают» при rate-limit gh.
    setOtpPending(prev => (entries.length > 0 || diag?.listed ? entries : prev));
    setOtpDiag(diag);
  }, []);
  // OTP-опрос — управляемый параметр prefs.otpPollSec (был хардкод 3333ms); usePoll паузит опрос на скрытой вкладке.
  usePoll(() => { void loadOtpPending(); }, prefs.otpPollSec * 1000);
  const checkFrac = lastCheckAt
    ? Math.min(1, Math.max(0, (now - lastCheckAt) / checkIntervalMs))
    : 0;
  const updateCase = Boolean(updateAvailable && remoteVersion);
  const showUpdateBadge = prefs.blocks.headerUpdate && (updateCase || frontendStale);
  const remoteTag = remoteVersion ? `v${remoteVersion} #${remotePr ?? 'manual'}` : '';
  const badgeTooltip = [
    frontendStale ? '⚠ ' + t('shell.frontendStale') : '',
    updateCase ? '⬇ ' + remoteTag : '',
  ].filter(Boolean).join(' • ');

  return (
    <header className="h-8 bg-gray-900/95 backdrop-blur-md border-b border-gray-800 sticky top-0 z-50">
      <div className="h-full flex items-center gap-2 px-3">
        <button type="button" onClick={() => setActiveTab('console')} className="flex items-center gap-1.5 shrink-0 hover:opacity-80">
          <span className="w-5 h-5 rounded bg-gradient-to-br from-emerald-500 via-cyan-500 to-blue-500 flex items-center justify-center font-bold text-[8px] text-white shadow shadow-emerald-500/25">
            ◆
          </span>
          <span className="text-xs font-bold gradient-text">drmAIcu</span>
        </button>
        <span className="text-gray-700">/</span>
        <span className="text-xs text-gray-400 font-semibold truncate" aria-live="polite">{tabLabel}</span>

        <div className="flex-1" />

        <div className="flex items-center gap-1.5">
          <MicBadge />
          <PrivacyBadge />
          <OtpBadge />
          <EditWrap group="header" k="headerDisks" className="inline-flex"><DiskCluster /></EditWrap>
          <Tooltip text={t('settings.editMode')} position="bottom">
            <button
              type="button"
              data-testid="header-editmode-toggle"
              onClick={() => updatePrefs({ editMode: !prefs.editMode })}
              aria-pressed={prefs.editMode}
              className={`w-6 h-6 rounded-md border flex items-center justify-center text-[11px] ${
                prefs.editMode
                  ? 'border-amber-400/70 bg-amber-500/15 text-amber-300'
                  : 'border-gray-700 bg-gray-800/60 text-gray-400 hover:text-gray-200'
              }`}
            >
              ✎
            </button>
          </Tooltip>
          <EditWrap group="header" k="headerBell" className="inline-flex"><OtpRequestsPopover
              pending={otpPending}
              diag={otpDiag}
              prs={openPrs}
              badgeCount={otpPendingCount}
              actionsCount={actionsCount}
              onRefresh={() => void loadOtpPending()}
              frontendStale={frontendStale}
              onRebuildFrontend={onRebuildFrontend}
              rebuildingFrontend={rebuildingFrontend}
              rebuildResult={rebuildResult}
            /></EditWrap>
          <EditWrap group="header" k="headerVersion" className="inline-flex"><span className="h-6 px-2 inline-flex items-center rounded-md border border-emerald-500/50 bg-emerald-500/10 text-[10px] font-mono font-bold text-emerald-300" title={version ?? ''}>
              {version ? `v${version}` : '…'}
            </span></EditWrap>
          <EditWrap group="header" k="headerWaves" className="inline-flex"><WaveStatus /></EditWrap>
          <EditWrap group="header" k="headerRunMetrics" className="inline-flex"><RunMetrics /></EditWrap>
          {!updateCase && (
            <Tooltip text={t('toast.openUpdates') + ' (fetch + apply from GitHub)'} position="bottom">
              <button
                type="button"
                onClick={onIncomingUpdate}
                disabled={incomingBusy || applyingPatch}
                aria-label={t('header.incomingUpdate')} data-testid="open-updates-btn"
                className="relative w-6 h-6 rounded-md bg-emerald-800/80 text-white hover:bg-emerald-700/80 disabled:opacity-40 flex items-center justify-center focus:outline-none"
              >
                <BorderArc frac={checkFrac} />
                <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" className="relative"><path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/></svg>
              </button>
            </Tooltip>
          )}
          <EditWrap group="header" k="headerUpdate" className="inline-flex">{showUpdateBadge && (
            <span className="flex items-center gap-1">
              <Tooltip text={badgeTooltip} position="bottom">
                <button
                  type="button"
                  // dist stale (без новой версии в GitHub) — локальная пересборка, без запроса на GitHub;
                  // настоящий update (⬇ vX) — обычный incoming.
                  onClick={() => (updateCase ? onIncomingUpdate() : onRebuildFrontend())}
                  disabled={incomingBusy || applyingPatch || rebuildingFrontend}
                  aria-label={badgeTooltip}
                  data-testid="update-badge"
                  className="relative h-6 px-2 rounded-md border border-amber-500/60 bg-amber-500/15 text-[10px] font-bold text-amber-300 hover:bg-amber-500/25 disabled:opacity-40"
                >
                  <PillContour frac={checkFrac} />
                  <span className="relative">
                    {updateCase ? <>⬇ {remoteTag}</> : <><WarningIcon /> dist</>}
                  </span>
                </button>
              </Tooltip>
              {updateCase && remoteVersion && (
                <button
                  type="button"
                  data-testid="skip-remote-version"
                  title={t('shell.skipVersion').replace('{v}', remoteVersion)}
                  onClick={() => onSkipVersion(remoteVersion)}
                  className="h-6 w-6 rounded-md border border-gray-700 bg-gray-800/70 text-[10px] font-bold text-gray-400 hover:text-red-300 hover:border-red-500/50"
                >✕</button>
              )}
            </span>
          )}</EditWrap>
        </div>
      </div>
    </header>
  );
}
