import { useCallback, useEffect, useMemo, useState } from 'react';
import type { SkillsCtl } from '../../hooks/useSkills';
import type { FileOpResult, MemoryExportResponse, MemoryProfilesResponse, SkillExecResult, SkillImportPreviewResult, SkillInfo, SkillPreviewResult, SkillRunResponse, SkillVerifyResult } from '../../types';
import { fetchSkillSource } from '../../services/skills';
import { exportMemoryApi, fetchMemoryProfiles, forgetMemoryApi, importMemoryApi, saveMemoryProfile } from '../../services/api';

interface SkillsTabProps {
  ctl: SkillsCtl;
  addLog: (entry: { time: string; level: 'info' | 'warn' | 'error' | 'success'; message: string; source: string }) => void;
}

const NEW_SKILL_MD = '---\nname: my-skill\nversion: 1.0.0\ndescription: Описание навыка\ncapabilities: [repos.status]\n---\n\n# my-skill\n\nИнструкции для агента...\n';
const NEW_SKILL_SCHEMA = '{\n  "type": "object",\n  "properties": {\n    "path": { "type": "string" }\n  }\n}\n';

const inputCls =
  'w-full rounded-lg border border-gray-700/70 bg-gray-950/70 px-3 py-2 text-xs text-gray-200 font-mono focus:border-cyan-500/60 focus:outline-none';
const btnCls =
  'px-3 py-1.5 rounded-lg text-xs font-bold border transition-all disabled:opacity-50';
const btnPrimary = `${btnCls} bg-cyan-500/15 border-cyan-400/50 text-cyan-300 hover:bg-cyan-500/25`;
const btnGhost = `${btnCls} bg-gray-800/60 border-gray-700/60 text-gray-300 hover:border-gray-500`;
const btnDanger = `${btnCls} bg-red-500/15 border-red-500/40 text-red-300 hover:bg-red-500/25`;

function levelBadge(permission: string | null | undefined): string {
  const p = (permission || '').split('.').pop() || '';
  if (p === 'read') return 'READ';
  if (p === 'write') return 'WRITE';
  if (p === 'critical') return 'CRITICAL';
  return p || '—';
}

export default function SkillsTab({ ctl, addLog }: SkillsTabProps) {
  const { skills, capabilities, metrics, index, notice, setNotice } = ctl;
  const [selected, setSelected] = useState<string | null>(null);
  const [editMd, setEditMd] = useState('');
  const [editSchema, setEditSchema] = useState('');
  const [diff, setDiff] = useState<SkillPreviewResult | null>(null);
  const [validateErrors, setValidateErrors] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [newName, setNewName] = useState('');
  const [newMd, setNewMd] = useState(NEW_SKILL_MD);
  const [newSchema, setNewSchema] = useState(NEW_SKILL_SCHEMA);
  const [execCap, setExecCap] = useState('');
  const [execParams, setExecParams] = useState('{}');
  const [execToken, setExecToken] = useState('');
  const [execResult, setExecResult] = useState<SkillExecResult | null>(null);
  const [importSource, setImportSource] = useState('');
  const [importPreview, setImportPreview] = useState<SkillImportPreviewResult | null>(null);
  const [importResult, setImportResult] = useState<SkillPreviewResult | null>(null);
  const [verifyResult, setVerifyResult] = useState<SkillVerifyResult | null>(null);
  const [mktPath, setMktPath] = useState('');
  const [mktKeyId, setMktKeyId] = useState('local-dev');
  const [mktResult, setMktResult] = useState<Record<string, unknown> | null>(null);
  const [filePath, setFilePath] = useState('');
  const [filePattern, setFilePattern] = useState('');
  const [fileContent, setFileContent] = useState('');
  const [fileToken, setFileToken] = useState('');
  const [fileResult, setFileResult] = useState<FileOpResult | null>(null);
  // lane57 R-178 MEMORY-PERSONA: панель памяти (профили/export/import/TTL)
  const [memProfiles, setMemProfiles] = useState<MemoryProfilesResponse | null>(null);
  const [memSel, setMemSel] = useState('');
  const [memName, setMemName] = useState('');
  const [memPersona, setMemPersona] = useState('');
  const [memToken, setMemToken] = useState('');
  const [memImport, setMemImport] = useState('');
  const [memForgetId, setMemForgetId] = useState('');
  const [memExport, setMemExport] = useState<MemoryExportResponse | null>(null);

  const loadMem = useCallback(async () => {
    const r = await fetchMemoryProfiles();
    if (r) {
      setMemProfiles(r);
      setMemSel(prev => prev || r.active_profile || r.default_profile);
    }
  }, []);

  const withConfirm = useCallback(
    async <T extends { status?: string; confirmation?: { id: string } }>(call: (token?: string) => Promise<T>): Promise<T> => {
      const r1 = await call(undefined);
      if (r1.status === 'confirmation_required' && r1.confirmation) {
        setMemToken(r1.confirmation.id);
        return await call(r1.confirmation.id);
      }
      return r1;
    },
    [],
  );

  const skill: SkillInfo | null = useMemo(
    () => skills.find(s => s.name === selected) ?? null,
    [skills, selected],
  );

  const skillCaps = useMemo(
    () => capabilities.filter(c => c.skill === selected),
    [capabilities, selected],
  );

  const loadSource = useCallback(async (name: string) => {
    const src = await fetchSkillSource(name);
    if (src) {
      setEditMd(src.skill_md);
      setEditSchema(src.tool_schema);
      setDiff(null);
      setValidateErrors(null);
    }
  }, []);

  useEffect(() => {
    if (selected) {
      void loadSource(selected);
      setExecResult(null);
      setDiff(null);
      setValidateErrors(null);
      const caps = capabilities.filter(c => c.skill === selected);
      if (caps.length > 0) setExecCap(caps[0].id);
    }
  }, [selected, capabilities, loadSource]);

  useEffect(() => {
    void loadMem();
  }, [loadMem]);

  const run = useCallback(async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  }, []);

  const onMemCreate = useCallback(() => {
    if (!memName.trim()) return;
    void run(async () => {
      const r = await withConfirm(t => saveMemoryProfile({ name: memName.trim(), persona: memPersona }, t));
      setNotice({
        kind: r.success && r.status === 'applied' ? 'ok' : 'err',
        text: r.status === 'applied' ? `Профиль ${r.profile?.name ?? memName} создан` : r.error || r.code || 'ошибка профиля',
      });
      if (r.status === 'applied') {
        setMemName('');
        setMemPersona('');
        await loadMem();
      }
    });
  }, [memName, memPersona, withConfirm, run, loadMem, setNotice]);

  const onMemApply = useCallback(() => {
    if (!memSel) return;
    void run(async () => {
      const r = await withConfirm(t => saveMemoryProfile({ id: memSel, set_active: true }, t));
      setNotice({
        kind: r.status === 'applied' ? 'ok' : 'err',
        text: r.status === 'applied' ? `Активный профиль: ${r.profile?.name ?? memSel}` : r.error || r.code || 'ошибка',
      });
      await loadMem();
    });
  }, [memSel, withConfirm, run, loadMem, setNotice]);

  const onMemExport = useCallback(() => {
    void run(async () => {
      const r = await exportMemoryApi();
      setMemExport(r);
      if (r?.export) {
        const blob = new Blob([JSON.stringify(r.export, null, 2)], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'drmaicu-memory-export.json';
        a.click();
        URL.revokeObjectURL(a.href);
      }
    });
  }, [run]);

  const onMemImport = useCallback(() => {
    if (!memImport.trim()) return;
    void run(async () => {
      let payload: unknown;
      try {
        payload = JSON.parse(memImport);
      } catch {
        setNotice({ kind: 'err', text: 'import: невалидный JSON' });
        return;
      }
      const r = await withConfirm(t => importMemoryApi(payload, t));
      setNotice({
        kind: r.success && r.status === 'applied' ? 'ok' : 'err',
        text: r.status === 'applied'
          ? `Импорт: профилей ${r.imported_profiles ?? 0}, фактов ${r.imported_facts ?? 0}`
          : r.error || r.code || 'импорт отклонён (fail-closed schema)',
      });
      if (r.status === 'applied') {
        setMemImport('');
        await loadMem();
      }
    });
  }, [memImport, withConfirm, run, loadMem, setNotice]);

  const onMemForget = useCallback((expired: boolean) => {
    void run(async () => {
      const body = expired ? { expired: true } : { id: memForgetId.trim() };
      const r = await withConfirm(t => forgetMemoryApi(body, t));
      setNotice({
        kind: r.success ? 'ok' : 'err',
        text: r.success ? (expired ? `TTL-sweep: удалено ${r.removed ?? 0}` : `Факт ${memForgetId} удалён`) : r.error || r.code || 'forget не удался',
      });
      await loadMem();
    });
  }, [memForgetId, withConfirm, run, loadMem, setNotice]);

  const onValidate = useCallback(() => {
    if (!selected) return;
    void run(async () => {
      const r = await ctl.validate(selected, editMd, editSchema);
      setValidateErrors(r.errors);
      setNotice(r.success ? { kind: 'ok', text: `${selected}: валидация OK` } : { kind: 'err', text: `${selected}: ${r.errors.join('; ')}` });
    });
  }, [ctl, selected, editMd, editSchema, run, setNotice]);

  const onPreview = useCallback(() => {
    if (!selected) return;
    void run(async () => {
      const r = await ctl.preview(selected, editMd, editSchema);
      setDiff(r);
      setValidateErrors(r.errors ?? null);
    });
  }, [ctl, selected, editMd, editSchema, run]);

  const onSave = useCallback(() => {
    if (!selected) return;
    void run(async () => {
      const okSave = await ctl.update(selected, editMd, editSchema);
      addLog({
        time: new Date().toLocaleTimeString(),
        level: okSave ? 'success' : 'error',
        message: okSave ? `Навык ${selected} сохранён (rev-бэкап)` : `Навык ${selected} не сохранён`,
        source: 'Skills',
      });
      if (okSave) await loadSource(selected);
    });
  }, [ctl, selected, editMd, editSchema, run, addLog, loadSource]);

    const onRunSkill = async () => {
    if (!selected) return;
    setBusy(true);
    try {
      const r = await fetch('/api/skills/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: selected, params: {} }),
      });
      const j = (await r.json()) as SkillRunResponse;
      setNotice({ kind: j.success ? 'ok' : 'err', text: j.success ? `skill ${j.skill} выполнен` : (j.error || j.code || 'run failed') });
    } catch {
      setNotice({ kind: 'err', text: 'нет ответа от /api/skills/run' });
    }
    setBusy(false);
  };

const onCreate = useCallback(() => {
    void run(async () => {
      const okC = await ctl.create(newName.trim(), newMd, newSchema);
      if (okC) {
        setShowNew(false);
        setSelected(newName.trim());
      }
    });
  }, [ctl, newName, newMd, newSchema, run]);

  const onExec = useCallback(() => {
    if (!execCap) return;
    let params: unknown = {};
    try {
      params = execParams.trim() ? JSON.parse(execParams) : {};
    } catch {
      setExecResult({ success: false, error: 'params: невалидный JSON' });
      return;
    }
    void run(async () => {
      const r = await ctl.exec(execCap, params, execToken.trim() || undefined);
      setExecResult(r);
      if (r.status === 'confirmation_required' && r.confirmation) {
        setExecToken(r.confirmation.id);
      }
    });
  }, [ctl, execCap, execParams, execToken, run]);

  const onPreviewImport = useCallback(() => {
    if (!importSource.trim()) return;
    void run(async () => {
      const r = await ctl.previewImport(importSource.trim());
      setImportPreview(r);
      setImportResult(null);
    });
  }, [ctl, importSource, run]);

  const onImport = useCallback(() => {
    if (!importSource.trim()) return;
    void run(async () => {
      const r = await ctl.importPkg(importSource.trim(), importPreview?.review_token);
      setImportResult(r as SkillPreviewResult);
      if (r.success) setImportPreview(null);
    });
  }, [ctl, importSource, importPreview, run]);

  const onVerify = useCallback(() => {
    if (!selected) return;
    void run(async () => {
      setVerifyResult(await ctl.verify(selected));
    });
  }, [ctl, selected, run]);

  const onMktSign = useCallback(() => {
    if (!mktPath.trim()) return;
    void run(async () => {
      const r = await ctl.mktSign(mktPath.trim(), mktKeyId.trim() || 'local-dev');
      setMktResult(r as unknown as Record<string, unknown>);
    });
  }, [ctl, mktPath, mktKeyId, run]);

  const onMktVerify = useCallback(() => {
    if (!mktPath.trim()) return;
    void run(async () => {
      const r = await ctl.mktVerify(mktPath.trim());
      setMktResult(r as unknown as Record<string, unknown>);
    });
  }, [ctl, mktPath, run]);

  const onMktInstall = useCallback(() => {
    if (!mktPath.trim()) return;
    void run(async () => {
      const r = await ctl.mktInstall(mktPath.trim());
      setMktResult(r as unknown as Record<string, unknown>);
    });
  }, [ctl, mktPath, run]);

  const onMktRevoke = useCallback((packageId: string) => {
    void run(async () => {
      const r = await ctl.mktRevoke(packageId, 'revoked via UI');
      setMktResult(r as unknown as Record<string, unknown>);
    });
  }, [ctl, run]);

  const onFileOp = useCallback((op: 'read' | 'list' | 'search' | 'write' | 'delete') => {
    void run(async () => {
      const params: Record<string, unknown> = { path: filePath.trim() };
      if (op === 'search') params.pattern = filePattern;
      if (op === 'write') params.content = fileContent;
      const r = await ctl.fileOp(op, params, fileToken.trim() || undefined);
      setFileResult(r);
      if (!r.success && r.code === 'confirmation_required' && r.confirmation) {
        setFileToken(r.confirmation.id);
      }
    });
  }, [ctl, filePath, filePattern, fileContent, fileToken, run]);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-lg font-bold text-white">🧩 Навыки (markdown-first)</h2>
          <p className="text-xs text-gray-400">
            Формат: <span className="font-mono">data/skills/&lt;name&gt;/skill.md</span> +{' '}
            <span className="font-mono">tool.schema.json</span>. Capabilities вызываются только через Gateway:{' '}
            <span className="font-mono">&lt;skill&gt;.&lt;cap&gt;</span> → target. exec p50:{' '}
            <span className="font-mono text-cyan-300">
              {metrics?.skill_execution_latency_p50_ms != null ? `${metrics.skill_execution_latency_p50_ms.toFixed(1)} ms` : '—'}
            </span>{' '}
            (цель ≤ 200 ms) · вызовов: {metrics?.exec_count ?? 0} · ошибок: {metrics?.exec_errors ?? 0}
          </p>
        </div>
        <div className="flex gap-2">
          <button type="button" className={btnGhost} onClick={() => void ctl.refresh()} disabled={busy}>
            ⟳ Обновить
          </button>
          <button type="button" className={btnPrimary} onClick={() => setShowNew(v => !v)}>
            + Новый навык
          </button>
          <button
            type="button"
            className={btnGhost}
            disabled={busy || !selected}
            title="R-120: запустить выбранный skill (результат через Gateway)"
            onClick={() => void onRunSkill()}
          >
            ▶ Run{selected ? `: ${selected}` : ''}
          </button>
        </div>
      </div>

      {notice && (
        <div
          role={notice.kind === 'err' ? 'alert' : 'status'}
          className={`px-4 py-2.5 rounded-lg border text-sm ${
            notice.kind === 'ok'
              ? 'bg-emerald-500/10 border-emerald-500/40 text-emerald-300'
              : 'bg-red-500/10 border-red-500/40 text-red-300'
          }`}
        >
          <span className="flex-1">{notice.text}</span>
          <button type="button" className="ml-3 opacity-70 hover:opacity-100" onClick={() => setNotice(null)}>
            ✕
          </button>
        </div>
      )}

      {showNew && (
        <div className="rounded-xl border border-cyan-500/30 bg-gray-900/70 p-4 space-y-2">
          <div className="text-sm font-bold text-cyan-300">Новый навык</div>
          <input
            className={inputCls}
            placeholder="имя (name): [a-z][a-z0-9_-]*"
            value={newName}
            onChange={e => setNewName(e.target.value)}
          />
          <textarea className={`${inputCls} h-40`} value={newMd} onChange={e => setNewMd(e.target.value)} aria-label="skill.md" />
          <textarea className={`${inputCls} h-28`} value={newSchema} onChange={e => setNewSchema(e.target.value)} aria-label="tool.schema.json" />
          <div className="flex gap-2">
            <button type="button" className={btnPrimary} onClick={onCreate} disabled={busy || !newName.trim()}>
              Создать
            </button>
            <button type="button" className={btnGhost} onClick={() => setShowNew(false)}>
              Отмена
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-3 space-y-2 lg:max-h-[70vh] lg:overflow-y-auto">
          {ctl.loading && <div className="text-xs text-gray-500">Загрузка…</div>}
          {!ctl.loading && skills.length === 0 && (
            <div className="text-xs text-gray-500">Навыков нет — создайте первый.</div>
          )}
          {skills.map(s => (
            <button
              key={s.name}
              type="button"
              onClick={() => setSelected(s.name)}
              className={`w-full text-left rounded-lg border px-3 py-2 transition-all ${
                selected === s.name
                  ? 'border-cyan-400/60 bg-cyan-500/10'
                  : 'border-gray-800 bg-gray-950/50 hover:border-gray-600'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-sm text-white">{s.name}</span>
                <span
                  className={`px-2 py-0.5 rounded text-[10px] font-bold border ${
                    s.valid
                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                      : 'bg-red-500/15 text-red-300 border-red-500/40'
                  }`}
                >
                  {s.valid ? `OK v${s.version}` : 'ОШИБКА'}
                </span>
              </div>
              <div className="text-[11px] text-gray-400 mt-0.5 line-clamp-2">{s.description}</div>
              <div className="text-[10px] text-gray-500 mt-0.5 font-mono">
                {s.capabilities.map(c => c.id).join(', ') || '—'}
              </div>
              {s.errors.length > 0 && (
                <div className="text-[10px] text-red-400 mt-0.5 font-mono">{s.errors[0]}</div>
              )}
            </button>
          ))}
        </div>

        <div className="lg:col-span-2 space-y-4">
          {skill && (
            <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4 space-y-3">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div className="font-mono text-sm text-white">
                  {skill.name} <span className="text-gray-500">v{skill.version}</span>
                </div>
                <div className="flex gap-2 flex-wrap">
                  <button type="button" className={btnGhost} onClick={() => void loadSource(skill.name)} disabled={busy}>
                    ⟳ Загрузить
                  </button>
                  <button type="button" className={btnGhost} onClick={onValidate} disabled={busy}>
                    ✓ Валидация
                  </button>
                  <button type="button" className={btnGhost} onClick={onPreview} disabled={busy}>
                    ◫ Preview diff
                  </button>
                  <button type="button" className={btnPrimary} onClick={onSave} disabled={busy}>
                    💾 Сохранить
                  </button>
                  <button
                    type="button"
                    className={btnGhost}
                    onClick={() => void run(async () => { await ctl.rollback(skill.name); await loadSource(skill.name); })}
                    disabled={busy}
                  >
                    ↩ Откат
                  </button>
                  <button type="button" className={btnGhost} onClick={onVerify} disabled={busy}>
                    🛡 Verify
                  </button>
                  <button
                    type="button"
                    className={btnDanger}
                    onClick={() => {
                      if (window.confirm(`Удалить навык ${skill.name}? (бэкап сохраняется)`)) {
                        void run(async () => {
                          await ctl.remove(skill.name);
                          setSelected(null);
                        });
                      }
                    }}
                    disabled={busy}
                  >
                    🗑 Удалить
                  </button>
                </div>
              </div>

              {validateErrors && (
                <div role="alert" className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300 font-mono whitespace-pre-wrap">
                  {validateErrors.length > 0 ? validateErrors.join('\n') : 'Валидация пройдена'}
                </div>
              )}

              {verifyResult && (
                <div role="status" className={`rounded-lg border px-3 py-2 text-xs font-mono whitespace-pre-wrap ${
                  verifyResult.ok ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200' : 'border-red-500/40 bg-red-500/10 text-red-200'
                }`}>
                  {verifyResult.ok
                    ? `rev/validate OK: ${verifyResult.name} rev ${verifyResult.rev ?? '—'} (sha256 файлов = index.json)`
                    : `rev/validate FAIL: ${JSON.stringify(verifyResult.mismatches ?? verifyResult.errors ?? verifyResult.error ?? verifyResult.code ?? '')}`}
                </div>
              )}

              <div className="space-y-1">
                <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider">Capabilities (через Gateway)</div>
                {skillCaps.length === 0 && <div className="text-xs text-gray-500">Нет зарегистрированных capabilities.</div>}
                {skillCaps.map(c => (
                  <div key={c.id} className="flex items-center gap-2 text-xs font-mono rounded-lg border border-gray-800 bg-gray-950/60 px-2 py-1.5 flex-wrap">
                    <span className="text-cyan-300">{c.id}</span>
                    <span className="text-gray-500">→</span>
                    <span className="text-gray-300">{c.target}</span>
                    <span className="px-1.5 py-0.5 rounded border bg-blue-500/15 text-blue-300 border-blue-500/30">{levelBadge(c.permission)}</span>
                    <span className={`px-1.5 py-0.5 rounded border ${
                      c.access === 'CRITICAL'
                        ? 'bg-red-500/15 text-red-300 border-red-500/40'
                        : c.access === 'WRITE'
                          ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                          : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                    }`}>{c.access ?? '—'}</span>
                    <span className="text-gray-500">{c.policy ?? '—'}</span>
                    <span className={`ml-auto ${c.schema ? 'text-emerald-400' : 'text-amber-400'}`}>
                      {c.schema ? 'schema OK' : 'schema —'}
                    </span>
                  </div>
                ))}
              </div>

              <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                <div>
                  <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider mb-1">skill.md</div>
                  <textarea className={`${inputCls} h-64`} value={editMd} onChange={e => setEditMd(e.target.value)} aria-label="Редактор skill.md" />
                </div>
                <div>
                  <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider mb-1">tool.schema.json</div>
                  <textarea className={`${inputCls} h-64`} value={editSchema} onChange={e => setEditSchema(e.target.value)} aria-label="Редактор tool.schema.json" />
                </div>
              </div>

              {diff && (
                <div>
                  <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider mb-1">Preview diff</div>
                  <pre className="max-h-56 overflow-auto rounded-lg border border-gray-800 bg-gray-950/80 p-3 text-[11px] font-mono text-gray-300 whitespace-pre-wrap">
                    {diff.diff || '(без изменений)'}
                  </pre>
                </div>
              )}

              <div className="rounded-lg border border-gray-800 bg-gray-950/60 p-3 space-y-2">
                <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider">Exec capability</div>
                <div className="flex gap-2 flex-wrap">
                  <select className={`${inputCls} w-auto`} value={execCap} onChange={e => setExecCap(e.target.value)} aria-label="Capability">
                    {skillCaps.map(c => (
                      <option key={c.id} value={c.id}>{c.id}</option>
                    ))}
                  </select>
                  <input className={`${inputCls} w-48`} placeholder="confirmation token" value={execToken} onChange={e => setExecToken(e.target.value)} aria-label="confirmation token" />
                  <button type="button" className={btnPrimary} onClick={onExec} disabled={busy || !execCap}>
                    ▶ Выполнить
                  </button>
                </div>
                <textarea className={`${inputCls} h-20`} value={execParams} onChange={e => setExecParams(e.target.value)} aria-label="params JSON" />
                {execResult && (
                  <pre role="status" className={`max-h-40 overflow-auto rounded-lg border p-3 text-[11px] font-mono whitespace-pre-wrap ${
                    execResult.success ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-200' : 'border-red-500/40 bg-red-500/5 text-red-200'
                  }`}>
                    {JSON.stringify(execResult, null, 2)}
                  </pre>
                )}
              </div>
            </div>
          )}

          <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4 space-y-2">
            <div className="text-sm font-bold text-white">📦 Локальный индекс пакетов (SKILL-04)</div>
            <p className="text-[11px] text-gray-500">
              Импорт = diff rev/validate + sha256 в index.json. Injection отключён: только skill.md + tool.schema.json, код не исполняется. Публикации нет (ADR-07).
            </p>
            <div className="flex gap-2 flex-wrap">
              <input className={`${inputCls} flex-1 min-w-52`} placeholder="путь к локальному пакету (каталог или .zip: skill.md + tool.schema.json)" value={importSource} onChange={e => setImportSource(e.target.value)} />
              <button type="button" className={btnGhost} onClick={onPreviewImport} disabled={busy || !importSource.trim()}>
                👁 Preview
              </button>
              <button type="button" className={btnPrimary} onClick={onImport} disabled={busy || !importSource.trim()}>
                ⇩ Импорт
              </button>
            </div>
            {importPreview && (
              <div className={`rounded-lg border p-3 space-y-2 ${importPreview.success ? 'border-cyan-500/30 bg-cyan-500/5' : 'border-amber-500/40 bg-amber-500/5'}`}>
                <div className="flex gap-2 flex-wrap text-[11px] font-mono">
                  <span className="text-gray-200">{importPreview.name ?? '?'} v{importPreview.version ?? '—'}</span>
                  <span className={`px-1.5 py-0.5 rounded border ${importPreview.checks?.injection.ok ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' : 'bg-red-500/15 text-red-300 border-red-500/40'}`}>
                    injection {importPreview.checks?.injection.ok ? 'OK' : importPreview.checks?.injection.reason ?? 'FAIL'}
                  </span>
                  <span className={`px-1.5 py-0.5 rounded border ${importPreview.checks?.manifest.present ? (importPreview.checks.manifest.ok ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' : 'bg-red-500/15 text-red-300 border-red-500/40') : 'bg-gray-800 text-gray-400 border-gray-700'}`}>
                    manifest {importPreview.checks?.manifest.present ? (importPreview.checks.manifest.ok ? `signed ${importPreview.checks.manifest.signer}` : importPreview.checks.manifest.reason) : 'unsigned'}
                  </span>
                  <span className={`px-1.5 py-0.5 rounded border ${importPreview.checks?.sandbox.ok ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' : 'bg-amber-500/15 text-amber-300 border-amber-500/40'}`}>
                    sandbox {importPreview.checks?.sandbox.reason ?? (importPreview.checks?.sandbox.ok ? 'ok' : '—')}
                  </span>
                  <span className="px-1.5 py-0.5 rounded border bg-blue-500/15 text-blue-300 border-blue-500/30">
                    default access {importPreview.checks?.access_default ?? 'READ'}
                  </span>
                  {importPreview.review_token && (
                    <span className="px-1.5 py-0.5 rounded border bg-gray-800 text-gray-400 border-gray-700">review_token single-use (TTL {importPreview.review_token_ttl}s)</span>
                  )}
                </div>
                {importPreview.errors && importPreview.errors.length > 0 && (
                  <div role="alert" className="text-[11px] text-red-300 font-mono whitespace-pre-wrap">{importPreview.errors.join('\n')}</div>
                )}
                <pre className="max-h-40 overflow-auto rounded-lg border border-gray-800 bg-gray-950/80 p-2 text-[11px] font-mono text-gray-300 whitespace-pre-wrap">
                  {importPreview.diff || '(без изменений)'}
                </pre>
              </div>
            )}
            {importResult && (
              <pre role="status" className={`max-h-40 overflow-auto rounded-lg border p-3 text-[11px] font-mono whitespace-pre-wrap ${
                importResult.success ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-200' : 'border-red-500/40 bg-red-500/5 text-red-200'
              }`}>
                {importResult.success ? `OK: ${importResult.name ?? ''}\n${importResult.diff ?? ''}` : JSON.stringify(importResult, null, 2)}
              </pre>
            )}
            <div className="space-y-1">
              {index && Object.keys(index.packages).length === 0 && (
                <div className="text-xs text-gray-500">Индекс пуст.</div>
              )}
              {index && Object.entries(index.packages).map(([name, e]) => (
                <div key={name} className="text-xs font-mono rounded-lg border border-gray-800 bg-gray-950/60 px-2 py-1.5 flex gap-2 flex-wrap items-center">
                  <span className="text-gray-200">{name}</span>
                  <span className="text-gray-500">v{e.version}</span>
                  {e.rev && <span className="px-1.5 py-0.5 rounded border bg-cyan-500/10 text-cyan-300 border-cyan-500/30">rev {e.rev.slice(-12)}</span>}
                  {e.signed && <span className="px-1.5 py-0.5 rounded border bg-emerald-500/15 text-emerald-300 border-emerald-500/30">signed</span>}
                  {Object.entries(e.files).map(([f, sha]) => (
                    <span key={f} className="text-gray-500">{f}:{sha.slice(0, 12)}…</span>
                  ))}
                  <span className="text-gray-600 ml-auto">{e.source === 'local' ? 'local' : e.source ?? ''}</span>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4 space-y-2">
            <div className="text-sm font-bold text-white">🛒 Маркетплейс пакетов (MKT-01/02, R-062/R-063)</div>
            <p className="text-[11px] text-gray-500">
              Локально, без публикации v1.0 (ADR-07): импорт из папки/.zip. Подпись HMAC-SHA256 + hash в manifest.json обязательна —
              неподписанный пакет не ставится (fail closed). Revocation: пакет в revoked-листе не ставится и удаляется из индекса.
            </p>
            <div className="flex gap-2 flex-wrap">
              <input className={`${inputCls} flex-1 min-w-52`} placeholder="путь к пакету (папка или .zip)" value={mktPath} onChange={e => setMktPath(e.target.value)} aria-label="marketplace path" />
              <input className={`${inputCls} w-36`} placeholder="key_id" value={mktKeyId} onChange={e => setMktKeyId(e.target.value)} aria-label="marketplace key_id" />
            </div>
            <div className="flex gap-2 flex-wrap">
              <button type="button" className={btnGhost} onClick={onMktSign} disabled={busy || !mktPath.trim()}>✒ Подписать</button>
              <button type="button" className={btnGhost} onClick={onMktVerify} disabled={busy || !mktPath.trim()}>✓ Verify</button>
              <button type="button" className={btnPrimary} onClick={onMktInstall} disabled={busy || !mktPath.trim()}>⇩ Установить</button>
            </div>
            {mktResult && (
              <pre role="status" className={`max-h-40 overflow-auto rounded-lg border p-3 text-[11px] font-mono whitespace-pre-wrap ${
                (mktResult as { success?: boolean }).success ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-200' : 'border-red-500/40 bg-red-500/5 text-red-200'
              }`}>
                {JSON.stringify(mktResult, null, 2)}
              </pre>
            )}
            <div className="space-y-1">
              {ctl.mkt && Object.keys(ctl.mkt.packages).length === 0 && Object.keys(ctl.mkt.revoked).length === 0 && (
                <div className="text-xs text-gray-500">Маркетплейс пуст — подпишите пакет и установите его.</div>
              )}
              {ctl.mkt && Object.entries(ctl.mkt.packages).map(([pid, e]) => (
                <div key={pid} className="text-xs font-mono rounded-lg border border-gray-800 bg-gray-950/60 px-2 py-1.5 flex gap-2 flex-wrap items-center">
                  <span className="text-gray-200">{pid}</span>
                  <span className="px-1.5 py-0.5 rounded border bg-emerald-500/15 text-emerald-300 border-emerald-500/30">signer: {e.signer}</span>
                  <span className="text-gray-500">hash:{e.hash.slice(0, 12)}…</span>
                  <span className="text-gray-600">{e.source}</span>
                  <button type="button" className={btnDanger} onClick={() => onMktRevoke(pid)} disabled={busy}>Отозвать</button>
                </div>
              ))}
              {ctl.mkt && Object.entries(ctl.mkt.revoked).map(([pid, e]) => (
                <div key={pid} className="text-xs font-mono rounded-lg border border-red-900/60 bg-red-950/30 px-2 py-1.5 flex gap-2 flex-wrap">
                  <span className="text-red-300">{pid}</span>
                  <span className="px-1.5 py-0.5 rounded border bg-red-500/15 text-red-300 border-red-500/40">REVOKED</span>
                  <span className="text-gray-500">{e.reason || e.revoked_at}</span>
                </div>
              ))}
            </div>
            {ctl.mktAudit.length > 0 && (
              <div className="space-y-1">
                <div className="text-[11px] font-bold text-gray-400 uppercase tracking-wider">Аудит (provenance)</div>
                {ctl.mktAudit.slice(-8).map((a, i) => (
                  <div key={i} className="text-[11px] font-mono text-gray-400 rounded border border-gray-800/70 bg-gray-950/50 px-2 py-1">
                    {a.ts} · {a.event} · {a.package_id ?? a.name ?? ''} {a.reason ? `· ${a.reason}` : ''} {a.signer ? `· ${a.signer}` : ''}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4 space-y-2">
            <div className="text-sm font-bold text-white">📁 Файлы (FILE-01, SKILL-03/R-075)</div>
            <p className="text-[11px] text-gray-500">
              Чтение/поиск/обзор в границах проекта (safe_path, symlink/reparse — keep, секреты не читаются).
              WRITE — только через single-use confirmation token; delete и системные области = CRITICAL.
              {ctl.contract && (
                <span> Контракт v{ctl.contract.contract_version}: {ctl.contract.access_classes.join('/')}</span>
              )}
            </p>
            <div className="flex gap-2 flex-wrap">
              <input className={`${inputCls} flex-1 min-w-52`} placeholder="путь (напр. notes/a.txt)" value={filePath} onChange={e => setFilePath(e.target.value)} aria-label="file path" />
              <input className={`${inputCls} w-44`} placeholder="regex для search" value={filePattern} onChange={e => setFilePattern(e.target.value)} aria-label="search pattern" />
            </div>
            <div className="flex gap-2 flex-wrap">
              <button type="button" className={btnGhost} onClick={() => onFileOp('read')} disabled={busy || !filePath.trim()}>Read</button>
              <button type="button" className={btnGhost} onClick={() => onFileOp('list')} disabled={busy}>List</button>
              <button type="button" className={btnGhost} onClick={() => onFileOp('search')} disabled={busy || !filePattern.trim()}>Search</button>
              <button type="button" className={btnPrimary} onClick={() => onFileOp('write')} disabled={busy || !filePath.trim()}>✎ Write</button>
              <button type="button" className={btnDanger} onClick={() => onFileOp('delete')} disabled={busy || !filePath.trim()}>🗑 Delete</button>
            </div>
            <textarea className={`${inputCls} h-20`} placeholder="content для Write" value={fileContent} onChange={e => setFileContent(e.target.value)} aria-label="file content" />
            <input className={`${inputCls} w-full`} placeholder="confirmation token (WRITE/CRITICAL — single-use, из confirmation_required)" value={fileToken} onChange={e => setFileToken(e.target.value)} aria-label="file confirmation token" />
            {fileResult && (
              <pre role="status" className={`max-h-48 overflow-auto rounded-lg border p-3 text-[11px] font-mono whitespace-pre-wrap ${
                fileResult.success ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-200' : 'border-red-500/40 bg-red-500/5 text-red-200'
              }`}>
                {JSON.stringify(fileResult, null, 2)}
              </pre>
            )}
          </div>

          <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4 space-y-2">
            <div className="text-sm font-bold text-white">🧠 Память агента — профили (R-178)</div>
            <p className="text-[11px] text-gray-500">
              Профили (persona/prefs/styles) привязываются к сессии и применяются к новым сессиям. Export — JSON с redaction секретов,
              local-only (privacy_mode — без cloud). Import / забывание — WRITE через single-use confirmation token (TTL 15 мин).
              TTL-expired факты не попадают в контекст.
            </p>
            <div className="flex gap-2 flex-wrap items-center">
              <select className={`${inputCls} w-auto`} value={memSel} onChange={e => setMemSel(e.target.value)} aria-label="Профиль памяти">
                {(memProfiles?.profiles ?? []).map(p => (
                  <option key={p.id} value={p.id}>{p.name}{p.is_active ? ' (active)' : ''}</option>
                ))}
              </select>
              <button type="button" className={btnPrimary} onClick={onMemApply} disabled={busy || !memSel}>
                ✓ Применить к сессии
              </button>
              <button type="button" className={btnGhost} onClick={() => void loadMem()} disabled={busy}>
                ⟳
              </button>
            </div>
            <div className="flex gap-2 flex-wrap">
              <input className={`${inputCls} w-44`} placeholder="новый профиль (name)" value={memName} onChange={e => setMemName(e.target.value)} aria-label="новый профиль" />
              <input className={`${inputCls} flex-1 min-w-52`} placeholder="persona (системный фрагмент профиля)" value={memPersona} onChange={e => setMemPersona(e.target.value)} aria-label="persona" />
              <button type="button" className={btnPrimary} onClick={onMemCreate} disabled={busy || !memName.trim()}>
                + Создать
              </button>
            </div>
            <div className="flex gap-2 flex-wrap">
              <button type="button" className={btnGhost} onClick={onMemExport} disabled={busy}>
                ⇩ Export JSON
              </button>
              <input className={`${inputCls} w-40`} placeholder="confirmation token" value={memToken} onChange={e => setMemToken(e.target.value)} aria-label="memory confirmation token" />
              <input className={`${inputCls} w-40`} placeholder="fact id для forget" value={memForgetId} onChange={e => setMemForgetId(e.target.value)} aria-label="fact id" />
              <button type="button" className={btnDanger} onClick={() => onMemForget(false)} disabled={busy || !memForgetId.trim()}>
                🗑 Forget факт
              </button>
              <button type="button" className={btnDanger} onClick={() => onMemForget(true)} disabled={busy}>
                🗑 Забыть expired (TTL)
              </button>
            </div>
            <textarea className={`${inputCls} h-20`} placeholder="import: JSON export (format drmaicu-memory-export v1)" value={memImport} onChange={e => setMemImport(e.target.value)} aria-label="memory import JSON" />
            <div className="flex gap-2 flex-wrap">
              <button type="button" className={btnPrimary} onClick={onMemImport} disabled={busy || !memImport.trim()}>
                ⇪ Import
              </button>
            </div>
            {memExport && (
              <pre role="status" className={`max-h-40 overflow-auto rounded-lg border p-3 text-[11px] font-mono whitespace-pre-wrap ${
                memExport.success ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-200' : 'border-red-500/40 bg-red-500/5 text-red-200'
              }`}>
                {JSON.stringify({ bytes: memExport.bytes, redacted: memExport.redacted, privacy_mode: memExport.privacy_mode, scope: memExport.scope, export: memExport.export }, null, 2)}
              </pre>
            )}
            {memProfiles && (
              <div className="text-[10px] text-gray-500 font-mono">
                state: {memProfiles.state} · active_session: {memProfiles.active_session || '—'} · active_profile: {memProfiles.active_profile} · профилей: {memProfiles.profiles.length}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
