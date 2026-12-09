import type { UpdateJournal } from '../../types';
import { cleanCommandOutput, formatDate, hasNpmWarnings, updateStateLabel } from '../tabs/updatePresentation';

interface FeedLine {
  key: string;
  time: number;
  text: string;
  tone: 'event' | 'env-ok' | 'env-fail' | 'patch';
}

export default function UpdateJournalPanel({
  busy,
  restarting,
  activity,
  live,
  patchLog,
}: {
  busy: boolean;
  restarting: boolean;
  activity: string;
  live: UpdateJournal | null;
  patchLog?: string[];
}) {
  const lines: FeedLine[] = [];
  (live?.events || []).forEach((event, i) => {
    const at = event.at ? Date.parse(event.at) : NaN;
    lines.push({
      key: `e-${i}`,
      time: Number.isNaN(at) ? 0 : at,
      tone: 'event',
      text: `${formatDate(event.at)} · ${updateStateLabel(event.state)}${event.step ? ' · ' + event.step : ''}${event.code ? ' · ' + event.code : ''}`,
    });
  });
  (live?.environment_steps || []).forEach(step => {
    const at = step.at ? Date.parse(step.at) : NaN;
    lines.push({
      key: `s-${step.step}`,
      time: Number.isNaN(at) ? 0 : at,
      tone: step.ok ? 'env-ok' : 'env-fail',
      text: `${step.step} · ${step.ok ? 'PASS' : 'FAIL'} · exit ${step.code ?? '—'}${step.diagnostic ? ' · ' + step.diagnostic : ''}`,
    });
  });
  (patchLog || []).slice(-50).forEach((entry, i) => {
    lines.push({ key: `p-${i}`, time: 0, tone: 'patch', text: `[patch] ${cleanCommandOutput(entry)}` });
  });
  lines.sort((a, b) => a.time - b.time);

  const toneClass = {
    event: 'text-gray-200',
    'env-ok': 'text-emerald-300',
    'env-fail': 'text-red-300',
    patch: 'text-amber-200/80',
  } as const;

  return (
    <section className="rounded-xl border border-cyan-500/40 bg-gray-950 p-4 space-y-2" aria-label="Единый журнал">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-bold text-cyan-200">Единый журнал (обновление + окружение + патчи)</h3>
        <span className="text-xs text-gray-400">{busy || restarting ? 'Обновляется автоматически' : 'Последняя операция'}</span>
      </div>
      {(busy || restarting) && <p className="text-sm text-cyan-300">{restarting ? 'Ожидание подтверждения перезапуска API' : activity}</p>}
      <div className="max-h-72 overflow-auto space-y-1 font-mono text-xs" role="log" aria-live="polite" aria-label="Единый журнал">
        {lines.map(line => (
          <div key={line.key} className={`border-b border-gray-800/80 py-1 ${toneClass[line.tone]}`}>{line.text}</div>
        ))}
        {!lines.length && <p className="text-gray-400">{busy ? 'Ожидание первого события сервера…' : 'Нет записей в журнале.'}</p>}
      </div>
      <p className="text-xs text-gray-500">События сервера, не имя COMMAND. Полный вывод доступен после завершения команды.</p>
    </section>
  );
}

export function EnvironmentStepList({ steps }: { steps?: UpdateJournal['environment_steps'] }) {
  if (!steps?.length) return null;
  return (
    <>
      {steps.map(item => (
        <div key={item.step} className="rounded-lg border border-gray-800 bg-gray-950/70 p-3">
          <div className="flex justify-between text-sm"><b className="text-gray-200">{item.step}</b><span className={item.ok ? (hasNpmWarnings(item) ? 'text-amber-300' : 'text-emerald-300') : 'text-red-300'}>{item.ok ? (hasNpmWarnings(item) ? 'Выполнен с предупреждениями' : 'Выполнен') : 'Ошибка'}</span></div>
          {(item.stderr || item.stdout) && <details className="mt-2 text-xs text-gray-400"><summary className="cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400 rounded">Вывод команды</summary><pre className="whitespace-pre-wrap max-h-48 overflow-auto">{[item.stdout, item.stderr].map(cleanCommandOutput).filter(Boolean).join('\n')}</pre></details>}
        </div>
      ))}
    </>
  );
}
