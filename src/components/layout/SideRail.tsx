import { useRef } from 'react';
import type { MouseEvent as ReactMouseEvent } from 'react';
import type { TabId } from '../../types';
import Tooltip from '../ui/Tooltip';
import { t } from '../../i18n';
import { usePrefs, updatePrefs } from '../../utils/prefs';

interface NavItem {
  id: TabId;
  icon: string;
  badge?: string;
}

interface NavGroup {
  key: string;
  iconClass: string;
  activeClass: string;
  items: NavItem[];
}

export interface RailBadges {
  agentsActive: number;
  agentsTotal: number;
  patchesPending: number;
  updateAvailable: boolean;
}

interface SideRailProps {
  activeTab: TabId;
  setActiveTab: (tab: TabId) => void;
  badges: RailBadges;
  onOpenSettings: () => void;
}

function groups(badges: RailBadges): NavGroup[] {
  return [
    {
      key: 'group.system',
      iconClass: 'text-emerald-400',
      activeClass: 'bg-emerald-500/10 border-l-2 border-emerald-400 text-emerald-200',
      items: [
        { id: 'console', icon: '🖥️' },
        { id: 'agents', icon: '🤖', badge: `${badges.agentsActive}/${badges.agentsTotal}` },
        { id: 'providers', icon: '🌐' },
        { id: 'project', icon: '🗂️' },
      ],
    },
    {
      key: 'group.tools',
      iconClass: 'text-sky-400',
      activeClass: 'bg-sky-500/10 border-l-2 border-sky-400 text-sky-200',
      items: [
        { id: 'patches', icon: '🔄', badge: badges.patchesPending > 0 ? String(badges.patchesPending) : undefined },
        { id: 'code', icon: '⟨⟩' },
        { id: 'tasks', icon: '☑️' },
        { id: 'plugins', icon: '🔌' },
        { id: 'skills', icon: '🧩' },
        { id: 'repositories', icon: '🗃️' },
        { id: 'md', icon: '📝' },
      ],
    },
    {
      key: 'group.domains',
      iconClass: 'text-fuchsia-400',
      activeClass: 'bg-fuchsia-500/10 border-l-2 border-fuchsia-400 text-fuchsia-200',
      items: [
        { id: 'voice', icon: '🎙️' },
        { id: 'mcp', icon: '🧊' },
        { id: 'screen', icon: '🖥️' },
        { id: 'auto', icon: '🛡️' },
        { id: 'router', icon: '🧭' },
        { id: 'failover', icon: '🔀' },
        { id: 'vibe', icon: '☁️' },
        { id: 'sandbox', icon: '🏖️' },
        { id: 'updates', icon: '⬇️', badge: badges.updateAvailable ? '!' : undefined },
      ],
    },
  ];
}

export default function SideRail({ activeTab, setActiveTab, badges, onOpenSettings }: SideRailProps) {
  const prefs = usePrefs();
  const asideRef = useRef<HTMLElement>(null);
  if (!prefs.blocks.rail) return null;
  const collapsed = prefs.railCollapsed;
  const navGroups = groups(badges);

  const startDrag = (e: ReactMouseEvent) => {
    if (collapsed) return;
    e.preventDefault();
    const rect = asideRef.current?.getBoundingClientRect();
    const onMove = (ev: MouseEvent) => {
      if (!rect) return;
      const w = Math.min(420, Math.max(56, ev.clientX - rect.left));
      updatePrefs({ railWidth: Math.round(w) });
    };
    const onUp = () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
  };

  return (
    <aside
      ref={asideRef}
      className="relative shrink-0 border-r border-gray-800 bg-gray-900/95 backdrop-blur-md sticky top-8 self-start flex flex-col transition-[width] duration-200"
      style={{ width: collapsed ? 56 : prefs.railWidth, height: 'calc(100vh - 6.5rem)' }}
      aria-label="Navigation rail"
    >
      <div className={`flex ${collapsed ? 'justify-center' : 'justify-end'} p-1.5`}>
        <Tooltip text={collapsed ? '»' : '«'} position="right">
          <button
            type="button"
            onClick={() => updatePrefs({ railCollapsed: !collapsed })}
            className="w-7 h-7 rounded-md text-gray-400 hover:text-white hover:bg-gray-800 text-xs font-bold"
            aria-label={collapsed ? 'Expand rail' : 'Collapse rail'}
          >
            {collapsed ? '»' : '«'}
          </button>
        </Tooltip>
      </div>
      <nav className="flex-1 overflow-y-auto overflow-x-hidden px-1.5 pb-2">
        {navGroups.map((group, gi) => (
          <div key={group.key}>
            {gi > 0 && <div className="border-t border-gray-800/80 mx-1 my-1.5" aria-hidden="true" />}
            {!collapsed && (
              <Tooltip position="right" text={t('desc.' + group.key)}>
                <div className="px-2 pb-1 text-[9px] font-bold tracking-widest text-gray-500 uppercase">{t(group.key)}</div>
              </Tooltip>
            )}
            <div className="space-y-0">
              {group.items.map(item => {
                const label = t('tab.' + item.id);
                const desc = t('desc.' + item.id);
                const active = activeTab === item.id;
                return (
                  <Tooltip key={item.id} position="right" text={collapsed ? `${label} — ${desc}` : desc}>
                    <button
                      type="button"
                      onClick={() => setActiveTab(item.id)}
                      aria-current={active ? 'page' : undefined}
                      className={`relative w-full flex items-center gap-2 h-8 rounded-md border-l-2 transition-colors ${
                        collapsed ? 'justify-center px-0' : 'px-2'
                      } ${
                        active
                          ? group.activeClass
                          : 'border-transparent text-gray-400 hover:bg-gray-800/60 hover:text-gray-200'
                      }`}
                    >
                      <span className={`text-sm shrink-0 ${active ? '' : group.iconClass}`} aria-hidden="true">{item.icon}</span>
                      {!collapsed && <span className="text-xs font-semibold truncate flex-1 text-left">{label}</span>}
                      {item.badge && (
                        <span className={`text-[9px] font-mono rounded-full ${item.badge === '!' ? 'bg-amber-500/20 text-amber-300 border border-amber-500/50' : 'bg-gray-700/70 text-gray-300'} ${collapsed ? 'absolute -top-1 -right-0.5 px-1 min-w-[14px] h-[14px] flex items-center justify-center' : 'px-1.5 py-px'}`}>
                          {item.badge}
                        </span>
                      )}
                    </button>
                  </Tooltip>
                );
              })}
            </div>
          </div>
        ))}
      </nav>
      <div
        className="absolute right-0 top-0 bottom-0 w-1.5 cursor-col-resize hover:bg-cyan-500/40 z-10"
        onMouseDown={startDrag}
        role="separator"
        aria-orientation="vertical"
        aria-label="Изменить ширину панели"
      />
      <div className={`border-t border-gray-800 p-1.5 ${collapsed ? 'flex justify-center' : ''}`}>
        <Tooltip position="right" text={t('tab.settings')}>
          <button
            type="button"
            onClick={onOpenSettings}
            className={`w-full flex items-center gap-2 h-9 rounded-lg text-gray-400 hover:bg-gray-800/60 hover:text-white ${collapsed ? 'justify-center px-0' : 'px-2'}`}
            aria-label={t('tab.settings')}
          >
            <span className="text-sm" aria-hidden="true">⚙️</span>
            {!collapsed && <span className="text-xs font-semibold">{t('tab.settings')}</span>}
          </button>
        </Tooltip>
      </div>
    </aside>
  );
}
