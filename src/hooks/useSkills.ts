import { useCallback, useEffect, useState } from 'react';
import {
  FileOp,
  FileOpResult,
  MarketplaceActionResult,
  MarketplaceAuditEntry,
  MarketplaceIndex,
  MarketplaceSignResult,
  MarketplaceVerifyResult,
  SkillCapabilityInfo,
  SkillContractInfo,
  SkillImportPreviewResult,
  SkillImportResult,
  SkillIndex,
  SkillInfo,
  SkillMetrics,
  SkillPreviewResult,
  SkillVerifyResult,
} from '../types';
import {
  createSkill,
  deleteSkill,
  execSkillCapability,
  fetchMarketplace,
  fetchMarketplaceAudit,
  fetchSkillCapabilities,
  fetchSkillContract,
  fetchSkillIndex,
  fetchSkills,
  fileSkillOp,
  importSkillPackage,
  installMarketplacePackage,
  previewSkillDiff,
  previewSkillImport,
  revokeMarketplacePackage,
  rollbackSkill,
  signMarketplacePackage,
  updateSkill,
  validateSkillDraft,
  verifyMarketplacePackage,
  verifySkill,
} from '../services/skills';
import { callWithConfirmation } from '../services/api';
import { usePanelsSnapshot } from './usePanelsSnapshot';

function sameJson(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function useSkills(enabled = true) {
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [capabilities, setCapabilities] = useState<SkillCapabilityInfo[]>([]);
  const [metrics, setMetrics] = useState<SkillMetrics | null>(null);
  const [index, setIndex] = useState<SkillIndex | null>(null);
  const [mkt, setMkt] = useState<MarketplaceIndex | null>(null);
  const [mktAudit, setMktAudit] = useState<MarketplaceAuditEntry[]>([]);
  const [contract, setContract] = useState<SkillContractInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const refresh = useCallback(async () => {
    const [s, caps, idx, m, ma, ct] = await Promise.all([
      fetchSkills(),
      fetchSkillCapabilities(),
      fetchSkillIndex(),
      fetchMarketplace(),
      fetchMarketplaceAudit(),
      fetchSkillContract(),
    ]);
    if (s) {
      setSkills(prev => (sameJson(s.skills, prev) ? prev : s.skills));
      setMetrics(prev => (sameJson(s.metrics, prev) ? prev : s.metrics));
    }
    setCapabilities(prev => (caps && !sameJson(caps, prev) ? caps : prev));
    setIndex(prev => (idx && !sameJson(idx, prev) ? idx : prev));
    setMkt(prev => (m && !sameJson(m.marketplace, prev) ? m.marketplace : prev));
    setMktAudit(prev => (ma && !sameJson(ma, prev) ? ma : prev));
    setContract(prev => (ct && !sameJson(ct, prev) ? ct : prev));
    setLoading(false);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);
  const panels = usePanelsSnapshot(enabled);
  useEffect(() => {
    const s = panels.skills;
    if (s?.skills) setSkills(prev => (sameJson(prev, s.skills) ? prev : s.skills as SkillInfo[]));
    if (s?.metrics) setMetrics(prev => (sameJson(prev, s.metrics) ? prev : s.metrics as SkillMetrics | null));
  }, [panels]);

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
    const r = await callWithConfirmation(async (tok) => {
      const rr = await rollbackSkill(name, tok);
      return { success: rr.ok, code: rr.code, confirmation_id: rr.confirmation_id, error: rr.error };
    }, `Откатить навык ${name} к последнему rev?`);
    notify(r.success, `${name}: откат к последнему rev`, r.error || 'откат не удался');
    await refresh();
    return r.success;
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

  const previewImport = useCallback(async (source: string): Promise<SkillImportPreviewResult> => {
    return previewSkillImport(source);
  }, []);

  const importPkg = useCallback(async (source: string, reviewToken?: string): Promise<SkillImportResult> => {
    const r = await importSkillPackage(source, reviewToken);
    notify(r.success, `Пакет импортирован: ${r.name ?? source} (rev ${r.rev ?? '—'})`, r.error || 'импорт не удался');
    await refresh();
    return r;
  }, [notify, refresh]);

  const verify = useCallback(async (name: string): Promise<SkillVerifyResult> => {
    const r = await verifySkill(name);
    notify(r.ok === true, `${name}: rev/validate OK (sha256 vs index)`, r.ok === false ? `${name}: mismatch — ${JSON.stringify(r.mismatches ?? r.errors ?? r.error ?? '')}` : 'verify не удался');
    return r;
  }, [notify]);

  const mktSign = useCallback(async (path: string, keyId: string): Promise<MarketplaceSignResult> => {
    const r = await signMarketplacePackage(path, keyId);
    notify(r.success, `Пакет подписан: ${r.package_id ?? path}`, r.error || 'подпись не удалась');
    await refresh();
    return r;
  }, [notify, refresh]);

  const mktVerify = useCallback(async (path: string): Promise<MarketplaceVerifyResult> => {
    return verifyMarketplacePackage(path);
  }, []);

  const mktInstall = useCallback(async (path: string): Promise<MarketplaceActionResult> => {
    const r = await installMarketplacePackage(path);
    notify(r.success, `Пакет установлен: ${r.package_id ?? path} (подпись ${r.signer ?? '—'})`,
      r.error || `установка отклонена: ${r.code ?? 'error'}`);
    await refresh();
    return r;
  }, [notify, refresh]);

  const mktRevoke = useCallback(async (packageId: string, reason: string): Promise<MarketplaceActionResult> => {
    const r = await revokeMarketplacePackage(packageId, reason);
    notify(r.success, `Пакет отозван: ${packageId}`, r.error || 'revocation не удался');
    await refresh();
    return r;
  }, [notify, refresh]);

  const fileOp = useCallback(async (op: FileOp, params: Record<string, unknown>, confirmationToken?: string): Promise<FileOpResult> => {
    const r = await fileSkillOp(op, params, confirmationToken);
    await refresh();
    return r;
  }, [refresh]);

  return {
    skills, capabilities, metrics, index, mkt, mktAudit, contract, loading, notice, setNotice,
    refresh, create, update, validate, preview, rollback, remove, exec, previewImport, importPkg, verify,
    mktSign, mktVerify, mktInstall, mktRevoke, fileOp,
  };
}

export type SkillsCtl = ReturnType<typeof useSkills>;
