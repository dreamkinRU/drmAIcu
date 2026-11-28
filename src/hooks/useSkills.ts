import { useCallback, useEffect, useState } from 'react';
import {
  SkillCapabilityInfo,
  SkillImportResult,
  SkillIndex,
  SkillInfo,
  SkillMetrics,
  SkillPreviewResult,
} from '../types';
import {
  createSkill,
  deleteSkill,
  execSkillCapability,
  fetchSkillCapabilities,
  fetchSkillIndex,
  fetchSkills,
  importSkillPackage,
  previewSkillDiff,
  rollbackSkill,
  updateSkill,
  validateSkillDraft,
} from '../services/skills';
import { POLL_INTERVALS } from '../utils/constants';

function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function useSkills() {
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [capabilities, setCapabilities] = useState<SkillCapabilityInfo[]>([]);
  const [metrics, setMetrics] = useState<SkillMetrics | null>(null);
  const [index, setIndex] = useState<SkillIndex | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const refresh = useCallback(async () => {
    const [s, caps, idx] = await Promise.all([fetchSkills(), fetchSkillCapabilities(), fetchSkillIndex()]);
    if (s) {
      setSkills(prev => (sameJson(s.skills, prev) ? prev : s.skills));
      setMetrics(prev => (sameJson(s.metrics, prev) ? prev : s.metrics));
    }
    setCapabilities(prev => (caps && !sameJson(caps, prev) ? caps : prev));
    setIndex(prev => (idx && !sameJson(idx, prev) ? idx : prev));
    setLoading(false);
  }, []);

  useEffect(() => {
    void refresh();
    const t = setInterval(refresh, POLL_INTERVALS.SKILLS);
    return () => clearInterval(t);
  }, [refresh]);

  const notify = useCallback((ok: boolean, okText: string, errText: string) => {
    setNotice(ok ? { kind: 'ok', text: okText } : { kind: 'err', text: errText });
  }, []);

  const create = useCallback(async (name: string, content: string, schema: string) => {
    const r = await createSkill(name, content, schema);
    notify(r.ok, `Навык ${name} создан`, r.error || 'создание не удалось');
    await refresh();
    return r.ok;
  }, [notify, refresh]);

  const update = useCallback(async (name: string, content?: string, schema?: string) => {
    const r = await updateSkill(name, content, schema);
    notify(r.ok, `${name}: сохранено (rev-бэкап создан)`, r.error || 'сохранение не удалось');
    await refresh();
    return r.ok;
  }, [notify, refresh]);

  const validate = useCallback(async (name: string, content?: string, schema?: string) => {
    return validateSkillDraft(name, content, schema);
  }, []);

  const preview = useCallback(async (name: string, content?: string, schema?: string): Promise<SkillPreviewResult> => {
    return previewSkillDiff(name, content, schema);
  }, []);

  const rollback = useCallback(async (name: string) => {
    const r = await rollbackSkill(name);
    notify(r.ok, `${name}: откат к последнему rev`, r.error || 'откат не удался');
    await refresh();
    return r.ok;
  }, [notify, refresh]);

  const remove = useCallback(async (name: string) => {
    const r = await deleteSkill(name);
    notify(r.ok, `${name}: удалён (бэкап сохранён)`, r.error || 'удаление не удалось');
    await refresh();
    return r.ok;
  }, [notify, refresh]);

  const exec = useCallback(async (capability: string, params: unknown, confirmationToken?: string) => {
    const r = await execSkillCapability(capability, params, confirmationToken);
    await refresh();
    return r;
  }, [refresh]);

  const importPkg = useCallback(async (source: string): Promise<SkillImportResult> => {
    const r = await importSkillPackage(source);
    notify(r.success, `Пакет импортирован: ${r.name ?? source}`, r.error || 'импорт не удался');
    await refresh();
    return r;
  }, [notify, refresh]);

  return {
    skills, capabilities, metrics, index, loading, notice, setNotice,
    refresh, create, update, validate, preview, rollback, remove, exec, importPkg,
  };
}

export type SkillsCtl = ReturnType<typeof useSkills>;
