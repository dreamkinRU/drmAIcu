import type { ReactNode } from 'react';
import { usePrefs, vis, setVis } from '../../utils/prefs';

type VisGroup = 'header' | 'footer' | 'master';

export function VisToggle({ group, k }: { group: VisGroup; k: string }) {
  const prefs = usePrefs();
  const on = vis(prefs, group, k);
  return (
    <button
      type="button"
      data-testid={`vis-toggle-${group}-${k}`}
      onClick={e => { e.stopPropagation(); e.preventDefault(); setVis(group, k, !on); }}
      title={on ? 'скрыть' : 'показать'}
      className={`absolute -top-1.5 -right-1.5 z-10 flex items-center justify-center w-4 h-4 rounded-full border text-[9px] leading-none shadow ${
        on
          ? 'border-cyan-400/60 bg-gray-900 text-cyan-300 hover:bg-cyan-500/20'
          : 'border-amber-400/70 bg-gray-900 text-amber-300 hover:bg-amber-500/20'
      }`}
    >
      {on ? '👁' : '✕'}
    </button>
  );
}

/**
 * EditWrap: в обычном режиме рендерит children только если элемент виден;
 * в editMode скрытые элементы показываются «призраками» (opacity + пунктир) с 👁-переключателем.
 */
export default function EditWrap({ group, k, children, className }: { group: VisGroup; k: string; children: ReactNode; className?: string }) {
  const prefs = usePrefs();
  const on = vis(prefs, group, k);
  if (!on && !prefs.editMode) return null;
  return (
    <div className={`relative ${!on ? 'opacity-40 border border-dashed border-amber-400/60 rounded-xl' : ''} ${className ?? ''}`}>
      {children}
      {prefs.editMode && <VisToggle group={group} k={k} />}
    </div>
  );
}
