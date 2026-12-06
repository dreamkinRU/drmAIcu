import { useEffect, useState } from 'react';
import { useSystemResources } from '../../hooks/useSystemResources';
import { t } from '../../i18n';

const DONE_LINGER_MS = 5000;

export default function BuildToast() {
  const { data } = useSystemResources();
  const [now, setNow] = useState(() => Date.now());
  const build = data?.ui_build ?? null;

  useEffect(() => {
    if (!build || (build.state !== 'building' && build.state !== 'done')) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [build?.state, build?.started, build?.finished]);

  if (!build) return null;
  if (build.state === 'building' && typeof build.started === 'number') {
    const elapsed = Math.max(0, Math.round((now / 1000 - build.started)));
    return (
      <div
        role="status"
        data-testid="build-toast"
        className="fixed top-16 right-5 z-50 rounded-xl border border-amber-500/50 bg-gray-900/95 backdrop-blur-md px-4 py-2.5 shadow-2xl"
      >
        <div className="flex items-center gap-2 text-xs font-bold text-amber-300">
          <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-400" aria-hidden="true" />
          {t('toast.buildUi')} {elapsed} сек
        </div>
      </div>
    );
  }
  if (build.state === 'done' && typeof build.finished === 'number' && now / 1000 - build.finished <= DONE_LINGER_MS / 1000) {
    const secs = Math.max(0, Math.round(((build.finished ?? 0) - (build.started ?? build.finished ?? 0))));
    return (
      <div
        role="status"
        data-testid="build-toast-done"
        className="fixed top-16 right-5 z-50 rounded-xl border border-emerald-500/50 bg-gray-900/95 backdrop-blur-md px-4 py-2.5 shadow-2xl"
      >
        <div className="text-xs font-bold text-emerald-300">
          ✓ {t('toast.buildUiDone')} ({secs} сек)
        </div>
      </div>
    );
  }
  return null;
}
