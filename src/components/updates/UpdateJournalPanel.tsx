import { useMemo, useState } from 'react';
import type { MergedPr, UpdateEnvStep, UpdateHistoryRecord, UpdateJournal, UpdateJournalEvent } from '../../types';
import { cleanCommandOutput, fmtVerPr, formatDate, hasNpmWarnings, journalStepLabel, mergedPrsFromCommits, updateStateLabel } from '../tabs/updatePresentation';
import { t } from '../../i18n';

type FeedTone = 'event' | 'pr' | 'env-ok' | 'env-fail' | 'patch' | 'error';
type Filter = 'all' | 'events' | 'env' | 'patches' | 'errors';

interface FeedLine {
  key: string;
  time: number;
  text: string;
  tone: FeedTone;
}

export default function UpdateJournalPanel({
  busy,
  restarting,
  activity,
  live,
  patchLog,
  history,
  mergedPrs,
}: {
  busy: boolean;
  restarting: boolean;
  activity: string;
  live: UpdateJournal | null;
  patchLog?: string[];
  history?: UpdateHistoryRecord[];
  mergedPrs?: MergedPr[] | null;
}) {
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');

  const lines: FeedLine[] = useMemo(() => {
    const out: FeedLine[] = [];
    const pushEvent = (event: UpdateJournalEvent, key: string) => {
      const at = event.at ? Date.parse(event.at) : NaN;
      const isErr = /fail|error/i.test(event.state || '') || (event.code !== undefined && event.code !== null && String(event.code) !== '0');
      out.push({
        key,
        time: Number.isNaN(at) ? 0 : at,
        tone: isErr ? 'error' : 'event',
        text: `${formatDate(event.at)} · ${updateStateLabel(event.state)}${event.step ? ' · ' + journalStepLabel(event.step) : ''}${event.code ? ' · ' + event.code : ''}`,
      });
    };
    const pushStep = (step: UpdateEnvStep, key: string) => {
      const at = step.at ? Date.parse(step.at) : NaN;
      out.push({
        key,
        time: Number.isNaN(at) ? 0 : at,
        tone: step.ok ? 'env-ok' : 'env-fail',
        text: `${journalStepLabel(step.step)} · ${step.ok ? 'PASS' : 'FAIL'} · exit ${step.code ?? '—'}${step.diagnostic ? ' · ' + step.diagnostic : ''}`,
      });
    };
    const pushMergedPrs = (rec: UpdateJournal | undefined, keyPrefix: string, at: number) => {
      mergedPrsFromCommits(rec?.incoming_commits).forEach((pr, i) => {
        out.push({
          key: `${keyPrefix}-pr-${i}`,
          time: at,
          tone: 'pr',
          text: `${t('shell.journalPrMerged').replace('{number}', String(pr.number))} · ${pr.title}${pr.sha ? ' · ' + pr.sha : ''}`,
        });
      });
    };
    (live?.events || []).forEach((event, i) => pushEvent(event, `e-${i}`));
    (live?.environment_steps || []).forEach(step => pushStep(step, `s-${step.step}`));
    if (live) {
      const at0 = live.created_at || live.started_at || '';
      pushMergedPrs(live, 'live', at0 ? Date.parse(at0) : 0);
    }
    (history || []).forEach(rec => {
      if (live?.id && rec.id && rec.id === live.id) return;
      const started = rec.created_at || rec.started_at || '';
      const t0 = started ? Date.parse(started) : 0;
      const prFor = (head?: string | null): number | null => {
        if (!head) return null;
        const h = head.slice(0, 12);
        const hit = (mergedPrs || []).find(p => p.sha && (p.sha === h || head.startsWith(p.sha) || p.sha.startsWith(h)));
        return typeof hit?.number === 'number' ? hit.number : null;
      };
      const versionArrow = rec.current_version && rec.target_version && rec.current_version !== rec.target_version
        ? ` · ${fmtVerPr(rec.current_version, prFor(rec.old_head))} → ${fmtVerPr(rec.target_version, prFor(rec.new_head || rec.remote_head))}`
        : '';
      out.push({
        key: `h-${rec.id || started || out.length}`,
        time: Number.isNaN(t0) ? 0 : t0,
        tone: 'event',
        text: t('shell.journalOp').replace('{id}', rec.id || '—').replace('{state}', updateStateLabel(rec.state)).replace('{at}', started ? formatDate(started) : '') + versionArrow,
      });
      pushMergedPrs(rec, `h-${rec.id}`, Number.isNaN(t0) ? 0 : t0);
      (rec.events || []).forEach((event, i) => pushEvent(event, `h-${rec.id}-e-${i}`));
      (rec.environment_steps || []).forEach(step => pushStep(step, `h-${rec.id}-s-${step.step}`));
    });
    (mergedPrs || []).forEach((pr, i) => {
      const at = pr.date ? Date.parse(pr.date) : NaN;
      out.push({
        key: `gh-pr-${pr.number ?? i}`,
        time: Number.isNaN(at) ? 0 : at,
        tone: 'pr',
        text: `${t('shell.journalPrMerged').replace('{number}', String(pr.number ?? '?'))} · ${pr.subject || ''}${pr.sha ? ' · ' + pr.sha : ''}${pr.date ? ' · ' + formatDate(pr.date) : ''}${pr.applied === true ? ' · ' + t('shell.appliedYes') : pr.applied === false ? ' · ' + t('shell.appliedNo') : ''}`,
      });
    });
    (patchLog || []).slice(-50).forEach((entry, i) => {
      out.push({ key: `p-${i}`, time: 0, tone: 'patch', text: `[patch] ${cleanCommandOutput(entry)}` });
    });
    // Новые записи сверху (обратная сортировка); patch-строки без метки времени — всегда первые, это живой хвост мастера.
    out.sort((a, b) => {
      const ta = a.tone === 'patch' ? Number.MAX_SAFE_INTEGER : a.time;
      const tb = b.tone === 'patch' ? Number.MAX_SAFE_INTEGER : b.time;
      return tb - ta;
    });
    return out;
  }, [live, patchLog, history, mergedPrs]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return lines.filter(l => {
      if (filter === 'events' && l.tone !== 'event' && l.tone !== 'pr') return false;
      if (filter === 'env' && l.tone !== 'env-ok' && l.tone !== 'env-fail') return false;
      if (filter === 'patches' && l.tone !== 'patch') return false;
      if (filter === 'errors' && l.tone !== 'error' && l.tone !== 'env-fail') return false;
      if (q && !l.text.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [lines, filter, query]);

  const toneClass: Record<FeedTone, string> = {
    event: 'text-gray-200',
    pr: 'text-violet-300',
    'env-ok': 'text-emerald-300',
    'env-fail': 'text-red-300',
    patch: 'text-amber-200/80',
    error: 'text-red-300',
  };
  const dotClass: Record<FeedTone, string> = {
    event: 'bg-cyan-400',
    pr: 'bg-violet-400',
    'env-ok': 'bg-emerald-400',
    'env-fail': 'bg-red-400',
    patch: 'bg-amber-400',
    error: 'bg-red-500',
  };
  const filters: { id: Filter; label: string }[] = [
    { id: 'all', label: t('shell.journalFilterAll') },
    { id: 'events', label: t('shell.journalFilterEvents') },
    { id: 'env', label: t('shell.journalFilterEnv') },
    { id: 'patches', label: t('shell.journalFilterPatches') },
    { id: 'errors', label: t('shell.journalFilterErrors') },
  ];

  return (
    <section data-testid="journal-panel" className="rounded-xl border border-cyan-500/40 bg-gray-950 p-4 space-y-2" aria-label={t('shell.journalTitle')}>
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <h3 className="font-bold text-cyan-200">{t('shell.journalTitle')}</h3>
        <span className="text-xs text-gray-400">{busy || restarting ? t('shell.journalLive') : t('shell.journalIdle')}</span>
      </div>
      <div className="flex items-center gap-1.5 flex-wrap">
        {filters.map(f => (
          <button
            key={f.id}
            type="button"
            onClick={() => setFilter(f.id)}
            className={`px-2 py-0.5 rounded-md text-[10px] font-mono border ${
              filter === f.id
                ? 'border-cyan-500/60 bg-cyan-500/15 text-cyan-200'
                : 'border-gray-700 bg-gray-900 text-gray-400 hover:text-gray-200'
            }`}
          >
            {f.label}
          </button>
        ))}
        <input
          type="search"
          value={query}
          onChange={e => setQuery(e.target.value)}
          placeholder={t('shell.journalSearch')}
          aria-label={t('shell.journalSearch')}
          className="ml-auto px-2 py-0.5 rounded-md text-[10px] font-mono border border-gray-700 bg-gray-900 text-gray-200 placeholder:text-gray-600 focus:border-cyan-500/60 focus:outline-none w-44"
        />
      </div>
      {(busy || restarting) && <p className="text-sm text-cyan-300">{restarting ? 'Ожидание подтверждения перезапуска API' : activity}</p>}
      <div className="max-h-72 overflow-auto space-y-1 font-mono text-xs" role="log" aria-live="polite" aria-label="Журнал">
        {filtered.map(line => (
          <div key={line.key} className={`flex items-baseline gap-2 border-b border-gray-800/80 py-1 ${toneClass[line.tone]}`}>
            <span aria-hidden="true" className={`inline-block w-1.5 h-1.5 rounded-full shrink-0 translate-y-[-1px] ${dotClass[line.tone]}`} />
            <span className="break-all">{line.text}</span>
          </div>
        ))}
        {!filtered.length && (
          <p className="text-gray-400">
            {busy ? t('shell.journalEmptyBusy') : lines.length ? t('shell.journalNoMatch') : (
              history && history.length > 0
                ? t('shell.journalLastOp').replace('{state}', updateStateLabel(history[0].state)).replace('{at}', formatDate(history[0].created_at)).replace('{count}', String(history.length))
                : t('shell.journalEmpty')
            )}
          </p>
        )}
      </div>
      <p className="text-xs text-gray-500">{t('shell.journalFooter')}</p>
    </section>
  );
}

export function EnvironmentStepList({ steps }: { steps?: UpdateJournal['environment_steps'] }) {
  if (!steps?.length) return null;
  return (
    <>
      {steps.map(item => (
        <div key={item.step} className="rounded-lg border border-gray-800 bg-gray-950/70 p-3">
          <div className="flex justify-between text-sm"><b className="text-gray-200">{item.step}</b><span className={item.ok ? (hasNpmWarnings(item) ? 'text-amber-300' : 'text-emerald-300') : 'text-red-300'}>{item.ok ? (hasNpmWarnings(item) ? 'Выполнено с предупреждениями' : 'Выполнено') : 'Ошибка'}</span></div>
          {(item.stderr || item.stdout) && <details className="mt-2 text-xs text-gray-400"><summary className="cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">Вывод команды</summary><pre className="whitespace-pre-wrap max-h-48 overflow-auto">{[item.stdout, item.stderr].map(cleanCommandOutput).filter(Boolean).join('\n')}</pre></details>}
        </div>
      ))}
    </>
  );
}
