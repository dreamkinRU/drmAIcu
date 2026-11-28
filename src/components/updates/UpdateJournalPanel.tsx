import type { UpdateJournal } from '../../types';
import { cleanCommandOutput, formatDate, hasNpmWarnings, updateStateLabel } from '../tabs/updatePresentation';

export default function UpdateJournalPanel({
  busy,
  restarting,
  activity,
  live,
}: {
  busy: boolean;
  restarting: boolean;
  activity: string;
  live: UpdateJournal | null;
}) {
  return (
    <section className="rounded-xl border border-cyan-500/40 bg-gray-950 p-4 space-y-2" aria-label="Журнал событий обновления">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-bold text-cyan-200">Журнал событий обновления</h3>
        <span className="text-xs text-gray-400">{busy || restarting ? 'Обновляется автоматически' : 'Последняя операция'}</span>
      </div>
      {(busy || restarting) && <p className="text-sm text-cyan-300">{restarting ? 'Ожидание подтверждения перезапуска API' : activity}</p>}
      <div className="max-h-72 overflow-auto space-y-1 font-mono text-xs" role="log" aria-live="polite" aria-label="События обновления">
        {(live?.events || []).map((event, i) => <div key={i} className="border-b border-gray-800 py-1 text-gray-200">
          <span className="text-gray-500">{formatDate(event.at)} · </span>{updateStateLabel(event.state)} {event.step ? '· ' + event.step : ''} {event.code ? '· ' + event.code : ''}
        </div>)}
        {(live?.environment_steps || []).map(step => <div key={step.step} className={step.ok ? 'text-emerald-300' : 'text-red-300'}>{step.step} · {step.ok ? 'PASS' : 'FAIL'} · exit {step.code ?? '—'} {step.diagnostic || ''}</div>)}
        {!live?.events?.length && <p className="text-gray-400">{busy ? 'Ожидание первого события сервера…' : 'Нет записанных событий.'}</p>}
      </div>
      <p className="text-xs text-gray-500">События сервера, не имена COMMAND. Полный вывод доступен после завершения команды.</p>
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
