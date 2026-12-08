import {
  McpExportInfo,
  McpHealthRow,
  McpMetrics,
  McpPermissionRow,
  McpServerExportInfo,
  McpServerInfo,
  McpServerToolsInfo,
  McpServerUpsert,
  McpToolInfo,
} from '../types';

async function j<T>(res: Response): Promise<T | null> {
  try {
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export async function fetchMcpServers(): Promise<McpServerInfo[] | null> {
  try {
    const res = await fetch('/api/mcp/servers');
    const data = await j<{ success: boolean; servers: McpServerInfo[] }>(res);
    return data?.success && Array.isArray(data.servers) ? data.servers : null;
  } catch {
    return null;
  }
}

export async function fetchMcpTools(): Promise<McpToolInfo[] | null> {
  try {
    const res = await fetch('/api/mcp/tools');
    const data = await j<{ success: boolean; tools: McpToolInfo[] }>(res);
    return data?.success && Array.isArray(data.tools) ? data.tools : null;
  } catch {
    return null;
  }
}

export async function fetchMcpPermissions(): Promise<{ identity: unknown; rows: McpPermissionRow[] } | null> {
  try {
    const res = await fetch('/api/mcp/permissions');
    const data = await j<{ success: boolean; identity: unknown; rows: McpPermissionRow[] }>(res);
    return data?.success ? { identity: data.identity, rows: data.rows } : null;
  } catch {
    return null;
  }
}

export async function fetchMcpMetrics(): Promise<McpMetrics | null> {
  try {
    const res = await fetch('/api/mcp/metrics');
    const data = await j<{ success: boolean } & McpMetrics>(res);
    return data?.success ? data : null;
  } catch {
    return null;
  }
}

export async function fetchMcpExport(): Promise<McpExportInfo | null> {
  try {
    const res = await fetch('/api/mcp/export');
    const data = await j<{ success: boolean } & McpExportInfo>(res);
    return data?.success ? data : null;
  } catch {
    return null;
  }
}

export async function fetchMcpServerTools(): Promise<McpServerToolsInfo | null> {
  try {
    const res = await fetch('/api/mcp/server/tools');
    const data = await j<McpServerToolsInfo>(res);
    return data?.success && Array.isArray(data.tools) ? data : null;
  } catch {
    return null;
  }
}

export async function fetchMcpServerExport(): Promise<McpServerExportInfo | null> {
  try {
    const res = await fetch('/api/mcp/server/export');
    const data = await j<McpServerExportInfo>(res);
    return data?.success ? data : null;
  } catch {
    return null;
  }
}

export async function callExportedMcpTool(name: string, args: Record<string, unknown>): Promise<Record<string, unknown>> {
  try {
    const res = await fetch('/api/mcp/rpc', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } }),
    });
    return (await j<Record<string, unknown>>(res)) ?? { error: 'no response' };
  } catch {
    return { error: 'network error' };
  }
}

export async function startMcpServer(id: string): Promise<{ success: boolean; error?: string; code?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/start`, { method: 'POST' });
    return (await j<{ success: boolean; error?: string; code?: string }>(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function stopMcpServer(id: string): Promise<{ success: boolean; error?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/stop`, { method: 'POST' });
    return (await j<{ success: boolean; error?: string }>(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function healthMcpServer(id: string): Promise<{ success: boolean; healthy?: boolean; latency_ms?: number | null; state?: string; error?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/health`);
    return (await j(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function callMcpTool(
  server: string,
  tool: string,
  params: Record<string, unknown>,
  confirmationToken?: string,
): Promise<Record<string, unknown>> {
  try {
    const res = await fetch('/api/mcp/tools/call', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ server, tool, params, confirmation_token: confirmationToken ?? null }),
    });
    return (await j<Record<string, unknown>>(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function saveMcpPermissions(
  server: string,
  toolPermissions: Record<string, string>,
): Promise<{ success: boolean; error?: string }> {
  try {
    const res = await fetch('/api/mcp/permissions', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ server, tool_permissions: toolPermissions }),
    });
    return (await j<{ success: boolean; error?: string }>(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function approveCapabilityConfirmation(cid: string): Promise<Record<string, unknown>> {
  try {
    const res = await fetch(`/api/agents/capabilities/confirmations/${encodeURIComponent(cid)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve: true }),
    });
    return (await j<Record<string, unknown>>(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}


export async function fetchMcpHealthAll(): Promise<Record<string, McpHealthRow> | null> {
  try {
    const res = await fetch('/api/mcp/health');
    const data = await j<{ success: boolean; servers: Record<string, McpHealthRow> }>(res);
    return data?.success && data.servers ? data.servers : null;
  } catch {
    return null;
  }
}

export async function upsertMcpServer(payload: McpServerUpsert): Promise<{ success: boolean; error?: string; code?: string; server?: unknown; start?: { state?: string } }> {
  try {
    const res = await fetch('/api/mcp/servers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    return (await j(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function deleteMcpServer(id: string): Promise<{ success: boolean; error?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}`, { method: 'DELETE' });
    return (await j<{ success: boolean; error?: string }>(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function restartMcpServer(id: string, confirmationToken?: string): Promise<{ success: boolean; state?: string; error?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/restart`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirmation_token: confirmationToken || undefined }),
    });
    return (await j(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function fetchMcpSecretKeys(id: string): Promise<string[] | null> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/secrets`);
    const data = await j<{ success: boolean; keys: string[] }>(res);
    return data?.success && Array.isArray(data.keys) ? data.keys : null;
  } catch {
    return null;
  }
}

export async function saveMcpSecrets(id: string, secrets: Record<string, string>): Promise<{ success: boolean; keys?: string[]; error?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/secrets`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ secrets }),
    });
    return (await j(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}

export async function deleteMcpSecret(id: string, key: string): Promise<{ success: boolean; keys?: string[]; error?: string }> {
  try {
    const res = await fetch(`/api/mcp/servers/${encodeURIComponent(id)}/secrets/${encodeURIComponent(key)}`, { method: 'DELETE' });
    return (await j(res)) ?? { success: false, error: 'no response' };
  } catch {
    return { success: false, error: 'network error' };
  }
}
