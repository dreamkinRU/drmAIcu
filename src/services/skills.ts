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
  SkillExecResult,
  SkillImportPreviewResult,
  SkillImportResult,
  SkillIndex,
  SkillInfo,
  SkillMetrics,
  SkillPreviewResult,
  SkillVerifyResult,
} from '../types';

async function j<T>(res: Response): Promise<T | null> {
  try {
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export async function fetchSkills(): Promise<{ skills: SkillInfo[]; metrics: SkillMetrics } | null> {
  try {
    const res = await fetch('/api/skills');
    const data = await j<{ success: boolean; skills: SkillInfo[]; metrics: SkillMetrics }>(res);
    return data?.success ? { skills: data.skills, metrics: data.metrics } : null;
  } catch {
    return null;
  }
}

export async function fetchSkillCapabilities(): Promise<SkillCapabilityInfo[] | null> {
  try {
    const res = await fetch('/api/skills/capabilities');
    const data = await j<{ success: boolean; capabilities: SkillCapabilityInfo[] }>(res);
    return data?.success && Array.isArray(data.capabilities) ? data.capabilities : null;
  } catch {
    return null;
  }
}

export async function fetchSkillMetrics(): Promise<SkillMetrics | null> {
  try {
    const res = await fetch('/api/skills/metrics');
    const data = await j<{ success: boolean; metrics: SkillMetrics }>(res);
    return data?.success ? data.metrics : null;
  } catch {
    return null;
  }
}

export async function fetchSkill(name: string): Promise<SkillInfo | null> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}`);
    const data = await j<{ success: boolean; skill: SkillInfo }>(res);
    return data?.success ? data.skill : null;
  } catch {
    return null;
  }
}

export async function fetchSkillSource(name: string): Promise<{ skill_md: string; tool_schema: string } | null> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}/source`);
    const data = await j<{ success: boolean; files: Record<string, string> }>(res);
    return data?.success ? { skill_md: data.files['skill.md'] ?? '', tool_schema: data.files['tool.schema.json'] ?? '' } : null;
  } catch {
    return null;
  }
}

export async function fetchSkillIndex(): Promise<SkillIndex | null> {
  try {
    const res = await fetch('/api/skills/index');
    const data = await j<{ success: boolean; index: SkillIndex }>(res);
    return data?.success ? data.index : null;
  } catch {
    return null;
  }
}

export async function execSkillCapability(
  capability: string,
  params: unknown,
  confirmationToken?: string,
): Promise<SkillExecResult> {
  try {
    const res = await fetch('/api/skills/exec', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ capability, params: params ?? {}, confirmation_token: confirmationToken ?? null }),
    });
    const data = await j<SkillExecResult>(res);
    return data ?? { success: false, error: `HTTP ${res.status}` };
  } catch {
    return { success: false, error: 'backend недоступен' };
  }
}

export async function createSkill(name: string, content: string, schema: string): Promise<{ ok: boolean; error?: string; errors?: string[] }> {
  try {
    const res = await fetch('/api/skills', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, content, schema }),
    });
    const data = await j<{ success: boolean; error?: string; errors?: string[] }>(res);
    return data?.success ? { ok: true } : { ok: false, error: data?.error, errors: data?.errors };
  } catch {
    return { ok: false, error: 'backend недоступен' };
  }
}

export async function updateSkill(
  name: string,
  content?: string,
  schema?: string,
): Promise<{ ok: boolean; error?: string; errors?: string[] }> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, schema }),
    });
    const data = await j<{ success: boolean; error?: string; errors?: string[] }>(res);
    return data?.success ? { ok: true } : { ok: false, error: data?.error, errors: data?.errors };
  } catch {
    return { ok: false, error: 'backend недоступен' };
  }
}

export async function validateSkillDraft(
  name: string,
  content?: string,
  schema?: string,
): Promise<{ success: boolean; errors: string[] }> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}/validate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, schema }),
    });
    const data = await j<{ success: boolean; errors: string[] }>(res);
    return data ?? { success: false, errors: ['backend недоступен'] };
  } catch {
    return { success: false, errors: ['backend недоступен'] };
  }
}

export async function previewSkillDiff(name: string, content?: string, schema?: string): Promise<SkillPreviewResult> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content, schema }),
    });
    return (await j<SkillPreviewResult>(res)) ?? { success: false, error: `HTTP ${res.status}` };
  } catch {
    return { success: false, error: 'backend недоступен' };
  }
}

export async function rollbackSkill(name: string, confirmationToken?: string): Promise<{ ok: boolean; error?: string; code?: string; confirmation_id?: string }> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}/rollback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_token: confirmationToken || undefined }),
    });
    const data = await j<{ success: boolean; error?: string }>(res);
    return data?.success ? { ok: true } : { ok: false, error: data?.error || 'откат не удался', code: (data as any)?.code, confirmation_id: (data as any)?.confirmation_id };
  } catch {
    return { ok: false, error: 'backend недоступен' };
  }
}

export async function deleteSkill(name: string): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}`, { method: 'DELETE' });
    const data = await j<{ success: boolean; error?: string }>(res);
    return data?.success ? { ok: true } : { ok: false, error: data?.error || 'удаление не удалось' };
  } catch {
    return { ok: false, error: 'backend недоступен' };
  }
}

export async function previewSkillImport(source: string): Promise<SkillImportPreviewResult> {
  try {
    const res = await fetch('/api/skills/import/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source }),
    });
    return (await j<SkillImportPreviewResult>(res)) ?? { success: false, error: `HTTP ${res.status}` };
  } catch {
    return { success: false, error: 'backend недоступен' };
  }
}

export async function importSkillPackage(source: string, reviewToken?: string): Promise<SkillImportResult> {
  try {
    const res = await fetch('/api/skills/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source, review_token: reviewToken ?? null }),
    });
    return (await j<SkillImportResult>(res)) ?? { success: false, error: `HTTP ${res.status}` };
  } catch {
    return { success: false, error: 'backend недоступен' };
  }
}

export async function verifySkill(name: string): Promise<SkillVerifyResult> {
  try {
    const res = await fetch(`/api/skills/${encodeURIComponent(name)}/verify`);
    return (await j<SkillVerifyResult>(res)) ?? { success: false, error: `HTTP ${res.status}` };
  } catch {
    return { success: false, error: 'backend недоступен' };
  }
}


export async function fetchMarketplace(): Promise<{ marketplace: MarketplaceIndex } | null> {
  try {
    const res = await fetch('/api/skills/marketplace');
    const data = await j<{ success: boolean; marketplace: MarketplaceIndex }>(res);
    return data?.success ? { marketplace: data.marketplace } : null;
  } catch {
    return null;
  }
}

export async function fetchMarketplaceAudit(): Promise<MarketplaceAuditEntry[] | null> {
  try {
    const res = await fetch('/api/skills/marketplace/audit');
    const data = await j<{ success: boolean; audit: MarketplaceAuditEntry[] }>(res);
    return data?.success && Array.isArray(data.audit) ? data.audit : null;
  } catch {
    return null;
  }
}

async function postMkt<T>(ep: string, body: Record<string, unknown>): Promise<T> {
  try {
    const res = await fetch(`/api/skills/marketplace/${ep}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return (await j<T>(res)) ?? ({ success: false, error: `HTTP ${res.status}` } as unknown as T);
  } catch {
    return { success: false, error: 'backend недоступен' } as unknown as T;
  }
}

export async function signMarketplacePackage(path: string, keyId: string): Promise<MarketplaceSignResult> {
  return postMkt<MarketplaceSignResult>('sign', { path, key_id: keyId });
}

export async function verifyMarketplacePackage(path: string): Promise<MarketplaceVerifyResult> {
  return postMkt<MarketplaceVerifyResult>('verify', { path });
}

export async function installMarketplacePackage(path: string): Promise<MarketplaceActionResult> {
  return postMkt<MarketplaceActionResult>('install', { path });
}

export async function revokeMarketplacePackage(packageId: string, reason: string): Promise<MarketplaceActionResult> {
  return postMkt<MarketplaceActionResult>('revoke', { package_id: packageId, reason });
}

// === SKILL-02 contract v2 + SKILL-03 file skills (R-074/R-075, lane12, issue #127) ===

export async function fetchSkillContract(): Promise<SkillContractInfo | null> {
  try {
    const res = await fetch('/api/skills/contract');
    const data = await j<{ success: boolean; contract: SkillContractInfo }>(res);
    return data?.success ? data.contract : null;
  } catch {
    return null;
  }
}

export async function fileSkillOp(
  op: FileOp,
  params: Record<string, unknown>,
  confirmationToken?: string,
): Promise<FileOpResult> {
  try {
    const body: Record<string, unknown> = { ...params };
    if (confirmationToken) body.confirmation_token = confirmationToken;
    const res = await fetch(`/api/skills/files/${op}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await j<FileOpResult>(res);
    return data ?? { success: false, error: `HTTP ${res.status}` };
  } catch {
    return { success: false, error: 'backend недоступен' };
  }
}
