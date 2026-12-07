export type AgentProviderId = 'ollama' | 'strata' | 'lmstudio' | 'bionic' | 'groq' | 'openrouter' | 'together' | 'huggingface' | 'gemini' | 'all';

export interface Agent {
  id: number;
  name: string;
  status: 'active' | 'frozen' | 'offline';
  task: string;
  stack: string[];
  progress: number;
  lastActivity: string;
  enabled: boolean;
  description: string;
  provider?: AgentProviderId;
  model?: string;
  systemPrompt?: string;
  isJudge?: boolean;
  tasksCompleted?: number;
  avgTps?: number;
  patchesCreated?: number;
  contextFiles?: string[];
}

export interface AgentPipelineStep {
  agentId: number;
  instruction?: string;
}

export interface AgentPipeline {
  id: string;
  name: string;
  description: string;
  steps: AgentPipelineStep[];
}

export interface Provider {
  name: string;
  status: 'online' | 'offline' | 'error';
  latency: number;
  models: number;
  description: string;
  url: string;
  enabled: boolean;
  apiKey?: string;
  getKeyUrl?: string;
}

export interface LogEntry {
  time: string;
  level: 'info' | 'warn' | 'error' | 'success';
  message: string;
  source: string;
  details?: string;
}

export interface CodeIssue {
  id: number;
  severity: 'critical' | 'warning' | 'info';
  line: string;
  title: string;
  description: string;
  fix: string;
  before: string;
  after: string;
  file: string;
  fixed: boolean;
  fixLog?: string[];
}

export interface Task {
  id: number;
  text: string;
  done: boolean;
  priority: 'high' | 'medium' | 'low';
  category: 'code' | 'general';
}

export interface MDFile {
  name: string;
  description: string;
  title?: string;
  deprecated?: boolean;
}

export interface OllamaModel {
  name: string;
  size_gb: number;
}

// lane17 LOCAL-CORE (R-069..R-072, issue #137): единый профиль провайдера + политика ADR-09
export interface LocalPolicy {
  adr: string;
  status: string;
  local_first: boolean;
  cloud: string;
  allow_cloud: boolean;
  cloud_fallback: string;
  marker: string;
  note: string;
}

export interface ProviderProfileRow {
  id: string;
  kind: string;
  protocol: string;
  streaming: string;
  auth: string;
  enabled: boolean;
  api_key_configured: boolean;
  base_url: string;
  health_path: string;
  health_style: string;
  timeout_sec: number;
  online: boolean | null;
  latency_ms: number;
  models_count: number;
  models?: string[];
  error?: string;
  status: string;
  degradation: string;
}

export interface TtftAgg {
  provider: string;
  model?: string;
  runs: number;
  avg_ttft_sec: number | null;
  avg_tps?: number | null;
  avg_elapsed_sec?: number | null;
  last_ttft_sec: number | null;
}

export interface ResourceClaim {
  id: string;
  consumer: string;
  vram_gb: number;
  model: string;
  priority: number;
  ts: number;
}

export interface ResourceView {
  vram: { supported: boolean; used_gb: number | null; total_gb: number | null; free_gb: number | null; gpus: number };
  vram_occupied_claims_gb: number;
  vram_free_after_claims_gb: number | null;
  ram: Record<string, unknown>;
  claims: ResourceClaim[];
  consumer_priority: Record<string, number>;
  governor: { max_workers: number | null; max_concurrent_calls: number | null; worker_count: number | null } | null;
  policy: string;
}

export interface ProvidersProfileSnapshot {
  schema_version: number;
  policy: LocalPolicy;
  providers: ProviderProfileRow[];
  context_limits: Record<string, { provider: string; model: string; context_tokens: number; limits: unknown; bounds: unknown }>;
  ttft: { per_model: TtftAgg[]; per_provider: TtftAgg[] };
  resources: ResourceView;
  generated_at: string;
}

// R-072: модельный реестр
export type ModelPurpose = 'chat' | 'vision' | 'stt' | 'tts' | 'code';

export interface ModelRegistryEntry {
  provider: string;
  model: string;
  name: string;
  kind: string;
  size_gb: number | null;
  quant: string | null;
  purposes: ModelPurpose[];
  capabilities: string[];
  source: string;
  last_used_at: string | null;
  usage_count: number;
  total_tokens: number;
  created_at: string;
  updated_at: string;
}

export interface RegistryMatrixRow {
  provider: string;
  model: string;
  kind: string;
  capabilities: string[];
  vram_gb: number | null;
  context_tokens: number | null;
  enabled: boolean;
  size_gb?: number | null;
  quant?: string | null;
  purposes?: ModelPurpose[];
  last_used_at?: string | null;
  usage_count?: number;
  success_rate?: number | null;
  avg_latency_ms?: number | null;
}

export interface PatchInfo {
  filename: string;
  filepath: string;
  patch_id: string;
  target_file: string;
  description: string;
  author: string;
  created_at: string;
  is_applied: boolean;
  file_exists: boolean;
  checksum_ok: boolean | null;
  content_length: number;
  has_content: boolean;
  error?: string;
  full_file_content?: string;
  patch_type?: string;
  diff?: string;
}

export interface CleanupRecommendation {
  action: 'keep' | 'delete' | 'review';
  reason: string;
}

export interface CleanupV2Item {
  path: string;
  size: number;
  size_human: string;
  category: string;
  action: 'keep' | 'delete' | 'review';
  safe: boolean;
  reason: string;
}

export interface CleanupV2Summary {
  total: number;
  by_category: Record<string, { count: number; bytes: number }>;
  delete_safe_count: number;
  delete_safe_bytes: number;
  delete_safe_human: string;
  review_count: number;
  review_bytes: number;
}

export interface CleanupV2ScanResult {
  success: boolean;
  files: CleanupV2Item[];
  summary?: CleanupV2Summary;
  error?: string;
}

export interface CleanupV2ApplyResult {
  success: boolean;
  processed: number;
  skipped: string[];
  archive_dir?: string;
  message?: string;
  error?: string;
}

export interface ScreenFixBackendsResult {
  success: boolean;
  already_ok?: boolean;
  installed: string[];
  failed: { module: string; package: string; ok: boolean; output: string }[];
  backends: Record<string, boolean>;
  still_missing: string[];
  message?: string;
  notes?: Record<string, string>;
  error?: string;
}

export interface ProjectFile {
  path: string;
  filename: string;
  size: number;
  size_human: string;
  modified: string;
  category: string;
  hash: string;
  preview: string;
  is_critical: boolean;
  is_important: boolean;
  extension: string;
  icon: string;
  is_duplicate: boolean;
  duplicates: string[];
  error?: string;
  cleanup?: CleanupRecommendation;
}

export interface ProjectStats {
  total: number;
  total_size: number;
  total_size_human: string;
  by_category: Record<string, number>;
  by_extension: Record<string, number>;
  duplicates_count: number;
  duplicates_groups: number;
  critical_count: number;
  important_count: number;
  trash_count: number;
  backup_count: number;
  cleanup_delete_count?: number;
  cleanup_review_count?: number;
}

export type TabId =
  | 'console'
  | 'panel'
  | 'agents'
  | 'providers'
  | 'models'
  | 'md'
  | 'code'
  | 'logs'
  | 'tasks'
  | 'patches'
  | 'project'
  | 'plugins'
  | 'repositories'
  | 'updates'
  | 'voice'
  | 'mcp'
  | 'skills'
  | 'screen'
  | 'auto'
  | 'router'
  | 'failover'
  | 'vibe'
  | 'sandbox';
;

export type PluginStatus = 'installed' | 'disabled' | 'loading' | 'running' | 'error' | 'update_available' | 'incompatible';

export interface PluginPermission {
  permission: string;
  level: 'read' | 'write' | 'critical';
  granted: boolean;
}

export interface PluginCapabilities {
  name: string;
  permission: string;
  policy: 'auto' | 'confirm' | 'critical';
  description: string;
}

export interface PluginInfo {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  api_version: string;
  status: PluginStatus;
  source: 'builtin' | 'installed';
  execution_mode: 'trusted_in_process' | 'isolated_process';
  enabled: boolean;
  last_error: string;
  permissions?: string[];
  settings_schema?: Record<string, { type: string; title?: string; default?: unknown; enum?: unknown[] }>;
  capabilities?: PluginCapabilities[];
  installed_at?: string;
}

export interface PluginPermissionRow {
  plugin: string;
  permissions: PluginPermission[];
  granted: string[];
}

export interface PluginConfirmation {
  id: string;
  plugin: string;
  capability: string;
  params: unknown;
  permission: string;
  policy: 'confirm' | 'critical';
  created: number;
  expires_in: number;
}

export type McpTransportKind = 'stdio' | 'sse' | 'streamable';

export type McpPermissionClass = 'read' | 'write' | 'critical';

export interface McpServerInfo {
  id: string;
  name: string;
  transport: McpTransportKind;
  enabled: boolean;
  state: 'stopped' | 'connecting' | 'running' | 'error';
  last_error: string | null;
  tools_count: number;
  config: Record<string, unknown>;
  secrets_keys?: string[];
}

export interface McpHealthRow {
  success: boolean;
  state?: string;
  healthy?: boolean;
  latency_ms?: number | null;
  error?: string;
  code?: string;
}

export interface McpServerUpsert {
  id: string;
  name?: string;
  transport: McpTransportKind;
  command?: string;
  args?: string[];
  url?: string;
  env?: Record<string, unknown>;
  headers?: Record<string, unknown>;
  allowed_hosts?: string[];
  enabled?: boolean;
  timeout_sec?: number;
  tool_permissions?: Record<string, string>;
  autostart?: boolean;
}

export interface McpToolInfo {
  server: string;
  tool: string;
  capability: string;
  permission: string;
  cls: McpPermissionClass;
  level: string;
  policy: 'auto' | 'confirm' | 'critical';
  server_state: string;
  input_schema?: unknown;
  description?: string;
}

export interface McpPermissionRow {
  server: string;
  tool: string;
  capability: string;
  cls: McpPermissionClass;
  permission: string;
  level: string;
  policy: string;
  synced: boolean;
}

export interface McpMetrics {
  mcp_tool_call_latency_p50: number | null;
  mcp_tool_call_latency_p95: number | null;
  mcp_tool_call_count: number;
  target_p50_ms: number;
}

export interface McpExportInfo {
  server_name: string;
  transport: string;
  entry: { command: string; args: string[]; cwd: string };
  ide_config: { mcpServers: Record<string, { command: string; args: string[]; cwd: string }> };
  notes: string;
}

export interface McpIdentity {
  principal: string;
  transport_binding: string;
  scopes: string[];
  confirmation: string;
}

export interface McpExportedTool {
  name: string;
  description: string;
  inputSchema: unknown;
  capability: string;
  permission: string;
  cls: McpPermissionClass;
  source: string;
}

export interface McpServerToolsInfo {
  success: boolean;
  read_only: boolean;
  stage: string;
  identity: McpIdentity;
  tools_count: number;
  tools: McpExportedTool[];
}

export interface McpServerExportInfo {
  success: boolean;
  server_name: string;
  protocol_version: string;
  read_only: boolean;
  stage: string;
  transports: {
    stdio: { command: string; args: string[]; cwd: string };
    http: { rpc: string; sse: string };
  };
  ide_config: { mcpServers: Record<string, { command: string; args: string[]; cwd: string }> };
  tools_count: number;
  tool_names: string[];
  identity: McpIdentity;
}

export interface PluginActivityEntry {
  ts: string;
  level: 'info' | 'warn' | 'error' | 'action';
  plugin: string | null;
  event: string;
  details?: Record<string, unknown>;
}

export interface PluginCatalogEntry {
  available: boolean;
  errors: string[];
  manifest?: PluginInfo;
  installed?: boolean;
  compatible?: boolean;
  permissions?: PluginPermission[];
}

// === Repos Plugin (sync.bat / GitHub Desktop replacement) ===

export interface RepoStatusEntry {
  code: string;
  file: string;
  staged: boolean;
  unstaged: boolean;
}

export interface RepoStatus {
  ok: boolean;
  path: string;
  branch: string;
  upstream: string;
  ahead: number;
  behind: number;
  changed: boolean;
  entries: RepoStatusEntry[];
  snapshot: string;
  snapshot_files: string[];
  /** Read-only identity flag (R-008/GIT-UX-01): true при detached HEAD (branch === 'HEAD'). */
  detached?: boolean;
  error?: string;
}

export interface RepoCommit {
  sha: string;
  author: string;
  date: string;
  subject: string;
  body?: string;
}

export interface RepoLog {
  ok: boolean;
  commits: RepoCommit[];
  error?: string;
}

export interface RepoBranch {
  name: string;
  sha: string;
  head: boolean;
  remote: boolean;
}

export interface RepoBranches {
  ok: boolean;
  current: string;
  branches: RepoBranch[];
  error?: string;
}

export interface RepoRemoteInfo {
  name: string;
  url: string;
}

export interface RepoRemote {
  ok: boolean;
  remotes: RepoRemoteInfo[];
  error?: string;
}

export interface RepoDiff {
  ok: boolean;
  staged: boolean;
  stat: string;
  error?: string;
}

export interface RepoFileContent {
  ok: boolean;
  path: string;
  size: number;
  encoding: string;
  content: string;
  error?: string;
}

export interface ReposDiagnostics {
  git: boolean;
  version: string | null;
}

export interface RepoSyncPreview {
  ok: boolean;
  path: string;
  branch: string;
  upstream: string;
  /** Read-only identity flag (R-008/GIT-UX-01): true при detached HEAD — Sync fail closed (R-007). */
  detached?: boolean;
  snapshot: string;
  snapshot_files: string[];
  changed: boolean;
  /** Актуально после git fetch в preview; иначе ahead/behind могут быть неточны. */
  fetch_ok?: boolean;
  fetch_error?: string;
  ahead?: number;
  behind?: number;
  incoming?: Array<{ sha: string; subject: string }>;
  stat: string;
  diff: string;
  truncated: boolean;
  omitted_files: Array<{ path: string; reason: string }>;
  complete: boolean;
  error?: string;
}

export interface RepoSyncStep {
  step: string;
  ok?: boolean;
  changed?: boolean;
  skipped?: boolean;
  note?: string;
  branch?: string;
  sha?: string;
  error?: string;
  last_merged?: string | null;
  remote?: string;
}

export interface RepoSyncResult {
  ok: boolean;
  steps: RepoSyncStep[];
  head?: string;
  committed?: boolean;
  commit_sha?: string | null;
  error?: string;
  rebase_conflict?: boolean;
  push_rejected?: boolean;
  /** Branch/upstream identity (R-007/GIT-01): sync fail-closed на detached HEAD и без upstream. */
  branch?: string;
  upstream?: string;
  snapshot_changed?: boolean;
  pulled?: Array<{ sha: string; subject: string }>;
  pulled_count?: number;
  /** Файлы, пришедшие с remote в pulled-коммитах (для честных подсказок после Sync). */
  pulled_files?: string[];
  /** Честные подсказки: что sync.bat делал сам (npm install/build/перезапуск), а плагин только рекомендует. */
  refresh_hints?: string[];

}

/** PATCHMASTER-мост (только чтение): журнал патчей и их статус синхронизации. */
export interface RepoPatchStatus {
  ok: boolean;
  path?: string;
  engine_blocked?: boolean;
  applied: Array<{ patch_id: string; target_file: string; files: string[]; applied_at: string }>;
  in_progress?: { patch_id: string; files: string[] } | null;
  unsynced_files: string[];
  changed?: boolean;
  error?: string;
}

/** Последний результат Sync для репозитория (персистентно в state плагина repos). */
export interface RepoLastSyncInfo {
  found: boolean;
  path?: string;
  finished_at?: string;
  result?: RepoSyncResult;
}

export interface SimpleGitResult {
  ok: boolean;
  error?: string;
  output?: string;
  branch?: string;
  sha?: string | null;
  created?: boolean;
  nothing_to_commit?: boolean;
}
export type ExecOutcome<T> =
  | { status: 'done'; result: T }
  | { status: 'confirmation_required'; confirmation: PluginConfirmation }
  | { status: 'error'; error: string; code: string };

// === Update Manager (UPD) — typed API contracts (R-022/UI-01) ===

export interface UpdateFrontendFacts {
  built?: boolean;
  index_path?: string;
  fingerprint?: string | null;
  assets?: number;
  updated_at?: string | null;
}

export interface UpdateVersionDates {
  running?: string | null;
  installed?: string | null;
  cached_remote?: string | null;
}

export interface UnpushedCommits {
  branch: string;
  track: string;
  count: number;
  commits: { sha: string; subject: string }[];
}

export interface OpenPrCheck {
  name: string;
  bucket: string;
}

export interface OpenPr {
  number: number;
  title: string;
  head: string;
  url: string;
  sha?: string | null;
  checks: 'none' | 'pending' | 'green' | 'red';
  checks_list?: OpenPrCheck[];
  created_at?: string | null;
  updated_at?: string | null;
  areas?: string[];
  draft?: boolean;
}

export interface PrConflictHunk {
  id: number;
  /** Сторона main («ours» / current change). */
  ours: string[];
  /** Сторона PR («theirs» / incoming change). */
  theirs: string[];
}

export interface PrConflictFile {
  path: string;
  hunks: PrConflictHunk[];
}

export interface PrConflictsResult {
  success: boolean;
  number?: number;
  title?: string;
  head?: string;
  head_ref?: string;
  base?: string;
  files?: PrConflictFile[];
  error?: string;
  code?: string;
}

export type PrHunkChoice = 'ours' | 'theirs' | 'both';

export interface PrHunkResolution {
  id: number;
  choice: PrHunkChoice;
  text?: string;
}

export interface PrFileResolution {
  path: string;
  resolved: boolean;
  hunks: PrHunkResolution[];
}

export interface ResolvePrResult {
  success: boolean;
  number?: number;
  head?: string;
  old_head?: string;
  head_ref?: string;
  pushed?: boolean;
  files?: string[];
  message?: string;
  error?: string;
  code?: string;
}

export interface MergedPr {
  number?: number;
  sha?: string;
  subject?: string;
  /** merge-коммит является предком локального HEAD (реально применён локально, а не только на GitHub); null при ошибке проверки. */
  applied?: boolean | null;
  /** Дата merge-коммита (ISO), если удалось прочитать из git log. */
  date?: string | null;
}

export interface BranchRow {
  branch: string;
  /** Коммитов в ветке вне origin/main. */
  ahead?: number;
  pr?: number | null;
  pr_title?: string | null;
  /** open | draft | merged | none */
  status?: string;
}

export interface UpdateVersions {
  running?: string;
  installed?: string | null;
  cached_remote?: string | null;
  /** Последний влитый PR по каждому ref (merge/squash); null — ручные коммиты, UI покажет #manual. */
  last_pr?: { installed?: number | null; remote?: number | null } | null;
  frontend?: UpdateFrontendFacts;
  unpushed?: UnpushedCommits | null;
  /** Коммиты на origin/main, которых нет в локальном HEAD (HEAD..origin/main); null при ошибке. */
  behind?: UnpushedCommits | null;
  open_prs?: OpenPr[] | null;
  /** Ошибка последнего получения open_prs (gh/API); null — ок. Показываем вместо молчаливого пустого списка. */
  open_prs_error?: string | null;
  /** Возраст кэша open_prs в секундах; null — кэша ещё нет. */
  open_prs_age_sec?: number | null;
  merged_prs?: MergedPr[] | null;
  /** Ветки origin (кроме main) со счётом коммитов вне main и привязкой к PR — «PR на ветках». */
  branches?: BranchRow[] | null;
  dates?: UpdateVersionDates;
  /** Некомиченные изменения (git status --porcelain); null при ошибке. */
  dirty_count?: number | null;
  /** Запущенный процесс backend. */
  process?: { pid?: number } | null;
}

export interface UpdateJournalEvent {
  at?: string;
  state?: string;
  step?: string;
  code?: string;
}

export interface UpdateEnvStep {
  step?: string;
  ok?: boolean;
  code?: number | string | null;
  at?: string;
  diagnostic?: string;
  stdout?: string;
  stderr?: string;
}

export interface UpdateChangeSummary {
  files?: string[];
  diff_stat?: string;
  requirements_changed?: boolean;
  npm_lock_changed?: boolean;
  frontend_changed?: boolean;
}

export interface UpdateBackupBundle {
  path?: string;
  size_bytes?: number;
  sha256?: string;
}

export interface UpdateIncomingCommit {
  sha: string;
  subject: string;
}

/** Journal/plan/state Update Manager (/api/updates/state, /progress, history records). */
export interface UpdateJournal {
  id?: string;
  state?: string;
  active_step?: string;
  created_at?: string;
  updated_at?: string;
  started_at?: string;
  finished_at?: string;
  duration_seconds?: number;
  ahead?: number;
  behind?: number;
  branch?: string;
  upstream?: string;
  remote?: string;
  remote_branch?: string;
  old_head?: string;
  remote_head?: string;
  new_head?: string;
  current_version?: string;
  target_version?: string;
  running_version?: string;
  installed_version?: string;
  blockers?: string[];
  local_files?: string[];
  incoming_commits?: UpdateIncomingCommit[];
  change_summary?: UpdateChangeSummary;
  migration_files?: string[];
  backup_ref?: string;
  backup_verified?: boolean;
  backup_bundle?: UpdateBackupBundle;
  committed?: boolean;
  commit_sha?: string | null;
  local_changes?: boolean;
  local_changes_restored?: boolean;
  restart_required?: boolean;
  restart_verified_at?: string;
  restart_health?: { version?: string; head?: string };
  environment_steps?: UpdateEnvStep[];
  events?: UpdateJournalEvent[];
  error?: string;
  error_code?: string;
  up_to_date?: boolean;
  manual?: boolean;
  note?: string;
}

export type UpdateProgress = UpdateJournal;

export type UpdateHistoryRecord = UpdateJournal;

export interface UpdateDiagnosticsGit {
  head?: string;
  branch?: string;
  upstream?: string;
  remote?: string;
  remote_branch?: string;
  remote_official?: boolean;
  error_code?: string;
}

export interface UpdateDiagnostics {
  journal?: Record<string, any>;
  lock?: { path?: string; present?: boolean };
  history_records?: number;
  backups?: { bundles?: number; bytes?: number };
  git?: UpdateDiagnosticsGit;
  restart?: { pending?: boolean; pid?: number | string | null; pid_alive?: boolean | null; verified?: boolean; verified_at?: string | null };
  frontend?: UpdateFrontendFacts;
  environment_steps?: UpdateEnvStep[];
}

export interface UpdatePatchesOverview {
  available?: boolean;
  total?: number;
  applied?: number;
  pending?: number;
  locked?: boolean;
  journal_pending?: boolean;
}

/** Единый read-model GET /api/updates/overview (R-003/UPD-03, read-only). */
export interface UpdateOverview {
  versions?: UpdateVersions;
  progress?: UpdateProgress;
  diagnostics?: UpdateDiagnostics;
  patches?: UpdatePatchesOverview;
  /** Read-only (R-004/UPD-04): есть ли обновление на origin/main относительно installed HEAD — версия отличается ИЛИ behind.count > 0 (PR без релиз-бампа тоже считаются). */
  update_available?: boolean;
}

export interface UpdateStateResponse {
  success: boolean;
  journal?: UpdateJournal;
  frontend?: UpdateFrontendFacts;
  error?: string;
  code?: string;
  plan?: UpdateJournal;
}

export interface UpdateOverviewResponse {
  success: boolean;
  overview?: UpdateOverview;
  error?: string;
  code?: string;
}

export interface UpdateHistoryResponse {
  success: boolean;
  history?: UpdateHistoryRecord[];
  error?: string;
  code?: string;
}

export interface UpdateProgressResponse {
  success: boolean;
  progress?: UpdateProgress;
  error?: string;
  code?: string;
}

// === Voice (lane3 VOICE, R-033..R-037) — /api/voice/* (api/routes_voice.py) ===

export interface VoiceBackendInfo {
  available: boolean;
  detail: string;
}

export interface VoiceResourceSample {
  supported: boolean;
  used_gb: number | null;
  total_gb: number | null;
  gpus?: number;
}

export interface VoiceResources {
  ram: VoiceResourceSample;
  vram: VoiceResourceSample;
  platform: string;
  sampled_at?: string;
}

export interface VoiceConsent {
  enabled: boolean;
  note?: string;
  at?: string;
}

export interface VoiceTierInfo {
  model: string;
  vram_gb: number;
  repo?: string;
}

export interface VoiceStatusResponse {
  success: boolean;
  correlation_id?: string;
  backends: Record<string, VoiceBackendInfo>;
  config: Record<string, unknown>;
  consent: VoiceConsent;
  resources: VoiceResources;
  tiers: Record<string, VoiceTierInfo>;
  error?: string;
}

export interface VoiceModelEntry {
  id: string;
  kind: string;
  tier?: string;
  model?: string;
  voice?: string;
  language?: string;
  vram_gb?: number;
  repo?: string;
  url?: string;
  file: string;
  installed: boolean;
  bytes: number;
}

export interface VoiceModelsResponse {
  success: boolean;
  catalog: Record<string, unknown>;
  models: VoiceModelEntry[];
  error?: string;
}

export interface VoiceMetricsResponse {
  success: boolean;
  counters: Record<string, number>;
  gauges: Record<string, number>;
  events: Array<Record<string, unknown>>;
  resources: VoiceResources;
  targets: { asr_wer_max: number; tts_p95_ms_max: number; voice_e2e_p50_ms_max: number };
  error?: string;
}

export interface VoiceJournalEntry {
  ts: string;
  kind: string;
  correlation_id?: string;
  heard?: string;
  answer?: string;
  text?: string;
  intent?: string;
  capability?: string | null;
  confirmation_required?: boolean;
  backend?: string;
  tier?: string;
  voice?: string;
  e2e_ms?: number;
  elapsed_ms?: number;
  cloud_asr_enabled?: boolean;
  note?: string;
  duration_sec?: number;
  preferred_tier?: string;
}

export interface VoiceJournalResponse {
  success: boolean;
  journal: VoiceJournalEntry[];
  error?: string;
}

export interface VoiceTurnResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  transcript?: string;
  intent?: string;
  capability?: string | null;
  action?: unknown;
  confirmation_required?: boolean;
  answer?: string;
  audio_b64?: string | null;
  e2e_ms?: number;
  asr?: Record<string, unknown>;
}

export interface VoiceSynthResponse {
  success: boolean;
  code?: string;
  error?: string;
  audio_b64?: string;
  format?: string;
  voice?: string;
  speed?: number;
  elapsed_ms?: number;
  correlation_id?: string;
}

// === Voice lane16 (§8.4, issue #136): R-080 STT-аудит, R-081 микрофонный канал, R-083 TTS-ответ ===

export interface VoiceAuditRow {
  tier: string;
  model: string;
  repo?: string;
  vram_gb: number;
  disk_gb?: number | null;
  params_m?: number | null;
  ru: string;
  wer_ru_est?: number | null;
  latency_class?: string | null;
  rtf_est?: number | null;
  role?: string;
  installed: boolean;
  bytes: number;
}

export interface VoiceAuditRecommendations {
  preferred_tier: string;
  long_audio_tier: string;
  notes: string[];
}

export interface VoiceAuditTargets {
  wer_target: number;
  p95_ms_target: number;
  report_file?: string;
}

export interface VoiceAuditReport {
  schema_version: number;
  generated_at: string;
  language: string;
  matrix: VoiceAuditRow[];
  runtime: Record<string, unknown>;
  benchmarks?: { language: string; tiers: Record<string, Record<string, unknown>> } | null;
  recommendations: VoiceAuditRecommendations;
  targets: VoiceAuditTargets;
  last_report_at?: string | null;
  correlation_id?: string;
}

export interface VoiceAuditResponse {
  success: boolean;
  correlation_id?: string;
  audit: VoiceAuditReport;
  last_report?: VoiceAuditReport | null;
  error?: string;
}

export interface VoiceAuditRunResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  report?: VoiceAuditReport;
}

export interface VoiceChannelEvent {
  type: string;
  ts?: number;
  [key: string]: unknown;
}

export interface VoiceChannelSegment {
  index: number;
  mode: string;
  duration_sec: number;
  bytes: number;
  transcript?: string | null;
  asr?: Record<string, unknown> | null;
}

export interface VoiceChannelState {
  recording: boolean;
  mode: string;
  vad_state: string;
  ptt: boolean;
  segments: number;
  buffered_bytes: number;
  sample_rate: number;
  local_only: boolean;
  cloud: string;
  last_transcript?: string | null;
}

export interface VoiceChannelStateResponse {
  success: boolean;
  correlation_id?: string;
  channel: VoiceChannelState;
  error?: string;
}

export interface VoiceChannelPushResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  channel: VoiceChannelState;
  events?: VoiceChannelEvent[];
  segment?: VoiceChannelSegment | null;
  recording: boolean;
  vad_state: string;
}

export interface VoiceVoiceInfo {
  id: string;
  language?: string;
  quality?: string;
  url?: string;
  installed: boolean;
  bytes: number;
}

export interface VoiceTtsStatus {
  enabled: boolean;
  voice?: string;
  speed: number;
  min_speed: number;
  max_speed: number;
  voices: VoiceVoiceInfo[];
}

export interface VoiceVoicesResponse {
  success: boolean;
  correlation_id?: string;
  tts: VoiceTtsStatus;
  error?: string;
}

export interface VoiceTtsConfigResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  tts?: Record<string, unknown>;
  loop?: Record<string, unknown>;
}

// === Voice lane25 (§8.4, issue #155): R-084 dialog / barge-in / wake word — /api/voice/session/* (api/routes_voice_session.py) ===

export interface VoiceWakeWordStatus {
  enabled: boolean;
  model: string;
  backend: string;
  threshold: number;
  refractory_ms: number;
  vram_gb: number;
  installed: boolean;
  available: boolean;
  reason: string;
  active?: boolean;
}

export interface VoiceSessionTurn {
  success: boolean;
  transcript?: string;
  intent?: string;
  capability?: string | null;
  confirmation_required?: boolean;
  answer?: string;
  audio_b64?: string | null;
  e2e_ms?: number;
  error?: string;
}

export interface VoiceSessionLastTurn {
  transcript?: string;
  intent?: string;
  capability?: string | null;
  confirmation_required?: boolean;
  answer?: string;
  has_audio?: boolean;
  e2e_ms?: number;
}

export interface VoiceSessionState {
  active: boolean;
  session_id?: string | null;
  state: string; // idle | armed | listening | speaking
  mode: string;
  wake_word: VoiceWakeWordStatus;
  barge_in: boolean;
  auto_continue: boolean;
  speaking: boolean;
  recording?: boolean;
  vad_state?: string;
  turns: number;
  segments?: number;
  claims: string[];
  asr_tier?: string | null;
  started_at?: number | null;
  last_activity?: number | null;
  session_timeout_sec: number;
  idle_unload_sec: number;
  max_turns: number;
  wake_window_until?: number | null;
  last_turn?: VoiceSessionLastTurn | null;
  local_only: boolean;
}

export interface VoiceSessionStateResponse {
  success: boolean;
  correlation_id?: string;
  session: VoiceSessionState;
  error?: string;
}

export interface VoiceSessionWakewordResponse {
  success: boolean;
  correlation_id?: string;
  wakeword: VoiceWakeWordStatus;
  error?: string;
}

export interface VoiceSessionStartResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  already_active?: boolean;
  session: VoiceSessionState;
  claims?: string[];
  asr_tier?: string | null;
  wakeword?: VoiceWakeWordStatus;
}

export interface VoiceSessionStopResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  already_stopped?: boolean;
  session: VoiceSessionState;
  events?: VoiceChannelEvent[];
}

export interface VoiceSessionPushResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  session: VoiceSessionState;
  events?: VoiceChannelEvent[];
  segment?: VoiceChannelSegment | null;
  turn?: VoiceSessionTurn | null;
  recording?: boolean;
  vad_state?: string;
}

export interface VoiceSessionInterruptResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  session: VoiceSessionState;
  events?: VoiceChannelEvent[];
}

export interface VoiceSessionPlaybackResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  session: VoiceSessionState;
  events?: VoiceChannelEvent[];
}

export interface VoiceSessionConfigPatch {
  wake_word_enabled?: boolean;
  threshold?: number;
  model?: string;
  refractory_ms?: number;
  barge_in?: boolean;
  auto_continue?: boolean;
  session_timeout_sec?: number;
  idle_unload_sec?: number;
  max_turns?: number;
}

export interface VoiceSessionConfigResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  wake_word?: Record<string, unknown>;
  dialog?: Record<string, unknown>;
}

// === Voice lane24 (§8.4, issue #154): R-082 intent-слой — текст/речь → intent+entities → capability через Gateway ===

export interface VoiceIntentModelInfo {
  provider?: string;
  model?: string;
  reason?: string;
}

export interface VoiceIntentParsed {
  ok: boolean;
  code?: string;
  schema_version?: number;
  source?: string;
  correlation_id?: string;
  text?: string;
  intent: string;
  entities?: Record<string, unknown>;
  confidence?: number;
  capability?: string | null;
  level?: string | null;
  params?: Record<string, unknown>;
  requires_confirmation?: boolean;
  parser?: string;
  model?: VoiceIntentModelInfo | null;
  parse_ms?: number;
  clarify?: string | null;
  error?: string;
}

export interface VoiceIntentParseResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  parsed?: VoiceIntentParsed;
}

export interface VoiceIntentRunResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  intent?: string;
  capability?: string | null;
  params?: Record<string, unknown>;
  action?: unknown;
  confirmation_required?: boolean;
  requires_confirmation?: boolean;
  clarify?: string;
  parsed?: VoiceIntentParsed;
}

// === Навыки (SKILL, lane3 Phase B: R-038..R-041) — markdown-first, capabilities через Gateway ===

export interface SkillCapabilityInfo {
  id: string;
  name: string;
  target: string;
  skill?: string;
  permission?: string | null;
  level?: string | null;
  policy?: string | null;
  access?: string | null;
  contract_version?: string;
  schema?: Record<string, unknown> | null;
  description?: string;
  source?: string;
}

export interface SkillInfo {
  name: string;
  version: string;
  description: string;
  author: string;
  format_version?: string;
  contract_version?: string;
  access?: string | null;
  valid: boolean;
  errors: string[];
  capabilities: SkillCapabilityInfo[];
  files: Record<string, string>;
  loaded_at: string;
  instructions?: string;
  schema?: Record<string, unknown> | null;
  path?: string;
}

export interface SkillMetrics {
  skill_execution_latency_p50_ms: number | null;
  exec_count: number;
  exec_errors: number;
  latency_window: number;
}

export interface SkillExecResult {
  success: boolean;
  code?: string;
  error?: string;
  errors?: string[];
  status?: string;
  capability?: string;
  target?: string;
  result?: unknown;
  confirmation?: PluginConfirmation;
}

// === SKILL-02 contract v2 + SKILL-03 file skills (R-074/R-075, lane12, issue #127) ===
export interface SkillContractInfo {
  contract_version: string;
  v1_format_version: string;
  access_classes: string[];
  access_policy: Record<string, string>;
  file_capabilities: Record<string, string>;
  files_namespace: string;
  backward_compatible: boolean;
  note?: string;
}

export type FileOp = 'read' | 'list' | 'search' | 'write' | 'delete';

export interface FileOpResult {
  success: boolean;
  code?: string;
  error?: string;
  access?: string;
  capability?: string;
  confirmation?: PluginConfirmation;
  result?: Record<string, unknown>;
}

export interface SkillIndexEntry {
  version: string;
  files: Record<string, string>;
  source?: string;
  imported_at?: string;
  updated_at?: string;
  rev?: string;
  revs?: string[];
  signed?: boolean;
  manifest_hash?: string | null;
  content_hash?: string;
}

export interface SkillIndex {
  schema_version: number;
  owner?: string;
  packages: Record<string, SkillIndexEntry>;
}

export interface SkillPreviewResult {
  success: boolean;
  name?: string;
  diff?: string;
  errors?: string[];
  changed?: boolean;
  code?: string;
  error?: string;
}

export interface SkillImportResult {
  success: boolean;
  code?: string;
  error?: string;
  name?: string;
  rev?: string;
  diff?: string;
  entry?: SkillIndexEntry;
  errors?: string[];
  signed?: boolean;
  checks?: SkillImportChecks;
  skill?: SkillInfo;
}

// === SKILL-04 import-before-trust (R-076, lane14, issue #134) ===

export interface SkillImportChecks {
  injection: { ok: boolean; reason?: string; files?: string[] };
  manifest: { present: boolean; ok?: boolean | null; reason?: string | null; signer?: string | null; hash?: string | null };
  sandbox: { ok: boolean; reason?: string; signer?: string };
  access_default?: string;
}

export interface SkillImportPreviewResult {
  success: boolean;
  code?: string | null;
  error?: string;
  errors?: string[];
  source?: string;
  name?: string;
  version?: string;
  files?: Record<string, string>;
  content_hash?: string;
  diff?: string;
  changed?: boolean;
  signed?: boolean;
  checks?: SkillImportChecks;
  review_token?: string;
  review_token_ttl?: number;
}

export interface SkillVerifyResult {
  success: boolean;
  code?: string;
  error?: string;
  ok?: boolean;
  indexed?: boolean;
  name?: string;
  rev?: string;
  version?: string;
  mismatches?: Record<string, { expected?: string; actual?: string }>;
  valid?: boolean;
  errors?: string[];
  note?: string;
}

export interface MarketplaceProvenance {
  package_id: string;
  who: { signer: string; key_id: string; author?: string };
  from: string;
  how: { alg: string; hash: string; files: Record<string, string>; sandbox?: string };
  name?: string;
  version?: string;
}

export interface MarketplacePackageEntry {
  package_id: string;
  name: string;
  version: string;
  hash: string;
  signer: string;
  key_id: string;
  alg: string;
  source: string;
  installed_at: string;
  files: Record<string, string>;
  provenance?: MarketplaceProvenance;
}

export interface MarketplaceRevokedEntry {
  name: string;
  version?: string;
  revoked_at: string;
  reason: string;
  by: string;
}

export interface MarketplaceIndex {
  schema_version: number;
  owner?: string;
  packages: Record<string, MarketplacePackageEntry>;
  revoked: Record<string, MarketplaceRevokedEntry>;
  keys: string[];
}

export interface MarketplaceAuditEntry {
  ts: string;
  event: string;
  package_id?: string;
  name?: string;
  version?: string;
  hash?: string;
  signer?: string;
  source?: string;
  reason?: string;
  [key: string]: unknown;
}

export interface MarketplaceVerifyResult {
  success: boolean;
  ok: boolean;
  reason?: string;
  signer?: string | null;
  hash?: string | null;
  alg?: string;
  package?: { name: string; version: string };
  files?: Record<string, string>;
  code?: string;
  error?: string;
}

export interface MarketplaceSignResult {
  success: boolean;
  code?: string;
  error?: string;
  package_id?: string;
  name?: string;
  version?: string;
  hash?: string;
  signer?: string;
  key_created?: boolean;
  signed_path?: string;
}

export interface MarketplaceActionResult {
  success: boolean;
  code?: string;
  error?: string;
  package_id?: string;
  name?: string;
  version?: string;
  hash?: string;
  signer?: string;
  revoked?: string[];
  removed_skills?: string[];
  skill?: SkillInfo;
}

export interface ScreenCaptureResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  png_b64?: string;
  width?: number;
  height?: number;
  at?: string;
  monitor?: number;
  backend?: string;
  bytes?: number;
  cache_path?: string | null;
}

export interface ScreenJournalEntry {
  ts: string;
  kind: string;
  monitor?: number;
  backend?: string;
  engine?: string;
  model?: string;
  tier?: string;
  width?: number;
  height?: number;
  bytes?: number;
  chars?: number;
  boxes?: number;
  elements?: number;
  elapsed_ms?: number;
  vram_mb?: number;
  cached?: boolean;
  langs?: string;
}

export interface ScreenJournalResponse {
  success: boolean;
  correlation_id?: string;
  journal: ScreenJournalEntry[];
  error?: string;
}

export interface ScreenMetricsResponse {
  success: boolean;
  correlation_id?: string;
  counters: Record<string, number>;
  gauges: Record<string, number>;
  events: Array<Record<string, unknown>>;
  resources: ScreenResources;
  targets: { vram_budget_utilization_max: number; ocr_cer_max_ru_en: number };
  error?: string;
}

export interface ScreenShotMeta {
  file: string;
  bytes: number;
  at: string;
}

export interface ScreenModelsResponse {
  success: boolean;
  correlation_id?: string;
  catalog: Record<string, unknown>;
  models: ScreenModelEntry[];
  error?: string;
}

export interface ScreenOcrResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  text?: string;
  engine?: string;
  boxes?: ScreenOcrBox[];
  langs?: string;
  words?: number;
  elapsed_ms?: number;
  shot?: ScreenShotInfo | null;
}

export interface ScreenResources {
  ram: { supported: boolean; used_gb: number | null; total_gb: number | null };
  vram: { supported: boolean; used_gb: number | null; total_gb: number | null; gpus?: number };
  platform: string;
  sampled_at?: string;
}

export interface ScreenBackendInfo {
  [backend: string]: boolean | string[];
}

export interface ScreenOcrBox {
  text: string;
  conf: number;
  left: number;
  top: number;
  width: number;
  height: number;
  line: number;
}

export interface ScreenModelEntry {
  id: string;
  kind: string;
  tier?: string;
  model?: string;
  engine?: string;
  vram_gb?: number;
  repo?: string;
  langs?: string;
  file?: string;
  installed: boolean;
  bytes: number;
}

export interface ScreenVisionTier {
  model: string;
  vram_gb: number;
  repo?: string;
}

export interface ScreenShotsResponse {
  success: boolean;
  correlation_id?: string;
  shots: ScreenShotMeta[];
  error?: string;
}

export interface ScreenDescribeResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  text?: string;
  elements?: ScreenVisionElement[];
  model?: string;
  vram_mb?: number;
  tier?: string;
  elapsed_ms?: number;
  shot?: ScreenShotInfo | null;
}

export interface ScreenVisionElement {
  label: string;
  role: string;
  bbox: [number, number, number, number] | null;
}

export interface ScreenStatusResponse {
  success: boolean;
  correlation_id?: string;
  backends: Record<string, unknown>;
  config: Record<string, unknown>;
  resources: ScreenResources;
  vision_tiers: Record<string, ScreenVisionTier>;
  ocr_engines: string[];
  error?: string;
}

export interface ScreenShotInfo {
  width: number;
  height: number;
  at: string;
  cache_path: string | null;
}

export interface ScreenAutoExecResponse {
  success: boolean;
  correlation_id?: string;
  status?: string;
  code?: string;
  error?: string;
  errors?: string[];
  capability?: string;
  confirmation?: unknown;
  permission?: string;
  result?: unknown;
  action?: string;
  backend?: string;
  point?: number[] | null;
  gate?: unknown;
  elapsed_ms?: number;
  completed?: number;
  total?: number;
  steps?: unknown[];
}

export interface ScreenAutoGateInfo {
  available: boolean;
  target_success_rate_min: number;
}

export interface ScreenAutoJournalResponse {
  success: boolean;
  correlation_id: string;
  journal: ScreenAutoJournalEntry[];
}

export interface ScreenAutoCapability {
  id: string;
  permission: string;
  level: string;
  policy: string;
  schema?: unknown;
  description?: string;
  source?: string;
}

export interface ScreenAutoGateStats {
  passed: number;
  blocked: number;
  total: number;
  success_rate: number | null;
  target_min: number;
}

export interface ScreenAutoMetricsResponse {
  success: boolean;
  correlation_id: string;
  counters: Record<string, number>;
  gauges: Record<string, number>;
  events: unknown[];
  resources: ScreenAutoResources;
  gate: ScreenAutoGateStats;
  targets: { computer_use_success_rate_min: number; max_batch_steps: number; max_text_len: number };
}

export interface ScreenAutoBackendInfo {
  available: boolean;
}

export interface ScreenAutoResources {
  ram: ScreenAutoResourceSample;
  vram: ScreenAutoResourceSample;
  platform: string;
  sampled_at: string;
}

export interface ScreenAutoStatusResponse {
  success: boolean;
  correlation_id: string;
  backends: Record<string, ScreenAutoBackendInfo>;
  autonomous: boolean;
  abort_set: boolean;
  screen: { width: number | null; height: number | null; monitor: number } | null;
  capabilities: ScreenAutoCapability[];
  gate: ScreenAutoGateInfo;
  limits: { max_text_len: number; max_clipboard_len: number; max_batch_steps: number };
  resources: ScreenAutoResources;
}

export interface ScreenAutoResourceSample {
  supported: boolean;
  used_gb: number | null;
  total_gb: number | null;
  gpus?: number;
}

export interface ScreenAutoGateCheckResponse {
  success: boolean;
  correlation_id?: string;
  verdict?: {
    allowed: boolean;
    reason: string;
    action?: string;
    target?: string | null;
    critical?: boolean;
    coords?: number[] | null;
    match_score?: number;
    model?: string | null;
    elapsed_ms?: number;
    correlation_id?: string;
  };
}

export interface ScreenAutoJournalEntry {
  ts: string;
  action?: string;
  result?: string;
  backend?: string;
  point?: number[] | null;
  critical?: boolean;
  reason?: string;
  elapsed_ms?: number;
  [key: string]: unknown;
}

export interface ScreenAutoCapabilitiesResponse {
  success: boolean;
  correlation_id: string;
  capabilities: ScreenAutoCapability[];
}

// lane18 SCREEN-UIA (issue #138): R-086 vision-индекс экрана (core/screen/index.py) + R-085 UIA-audit (core/screen/uia_audit.py)
export interface ScreenIndexElement {
  label: string;
  role: string;
  bbox: number[] | null;
  bbox_abs: number[] | null;
  text: string;
  state: string;
}

export interface ScreenIndexShotMeta {
  width: number;
  height: number;
  at: string;
  backend?: string;
  bytes?: number;
  cache_path?: string | null;
}

export interface ScreenIndexDocument {
  schema_version: number;
  kind: string;
  at: string;
  monitor: number;
  shot: ScreenIndexShotMeta | null;
  model: string | null;
  tier: string | null;
  vram_mb: number | null;
  vram_usage: number | null;
  router: Record<string, unknown>;
  elapsed_ms: number;
  summary: string;
  active_window: string;
  notable_states: string[];
  elements: ScreenIndexElement[];
  prompt_chars: number;
}

export interface ScreenIndexStatusResponse {
  success: boolean;
  correlation_id: string;
  index: {
    index_dir: string;
    available: boolean;
    entries: number;
    dir_bytes: number;
    latest: {
      at: string;
      model: string | null;
      tier: string | null;
      vram_mb: number | null;
      vram_usage: number | null;
      elapsed_ms: number;
      elements: number;
      summary: string;
      active_window: string;
      shot: ScreenIndexShotMeta | null;
    } | null;
    resources_now: { ram?: unknown; vram?: { supported: boolean; used_gb: number | null; total_gb: number | null } };
    vram_usage_now: number | null;
    router: Record<string, unknown>;
    limits: Record<string, number>;
  };
}

export interface ScreenIndexLatestResponse {
  success: boolean;
  correlation_id: string;
  document?: ScreenIndexDocument;
  code?: string;
}

export interface ScreenIndexQueryMatch {
  source: string;
  at: string | null;
  kind: 'summary' | 'element';
  label: string;
  role?: string;
  text?: string;
  state?: string;
  bbox?: number[] | null;
  bbox_abs?: number[] | null;
  active_window?: string;
  score: number;
  model?: string | null;
}

export interface ScreenIndexQueryResponse {
  success: boolean;
  correlation_id: string;
  query: string;
  matches: ScreenIndexQueryMatch[];
  scanned_docs: number;
}

export interface ScreenIndexRefreshResponse {
  success: boolean;
  correlation_id: string;
  document?: ScreenIndexDocument;
  stored?: string;
  code?: string;
  error?: string;
}

export interface ScreenUiaAuditBackendProbe {
  platform: string;
  comtypes: boolean;
  pywinauto: boolean;
  win32api: boolean;
  psutil: boolean;
}

export interface ScreenUiaAuditApp {
  process: string;
  pid: number | null;
  title: string;
  class_name: string;
  accessible: 'yes' | 'partial' | 'no';
  nodes_scanned: number;
  depth_limited: boolean;
  interactive: Record<string, number>;
  interactive_total: number;
  sample: { name: string; automation_id: string; control_type: string; rect: unknown }[];
  vision_fallback: boolean;
  error: string | null;
}

export interface ScreenUiaAuditReport {
  schema_version: number;
  kind: string;
  generated_at: string;
  platform: string;
  backends: ScreenUiaAuditBackendProbe;
  limits: Record<string, number>;
  targets: string[];
  apps: ScreenUiaAuditApp[];
  summary: {
    apps_total: number;
    accessible_yes: number;
    accessible_partial: number;
    accessible_no: number;
    vision_fallback_apps: string[];
  };
  recommendations: string[];
  elapsed_ms: number;
}

export interface ScreenUiaAuditStatusResponse {
  success: boolean;
  correlation_id: string;
  backends: ScreenUiaAuditBackendProbe;
  report_available: boolean;
  report_at: string | null;
  summary: ScreenUiaAuditReport['summary'] | null;
  report_path: string;
  report: ScreenUiaAuditReport | null;
}

export interface ScreenUiaAuditRunResponse {
  success: boolean;
  correlation_id: string;
  report?: ScreenUiaAuditReport;
  code?: string;
  error?: string;
}

// lane23 SCREEN-GUARD (issue #148): R-088 guardrails (core/screen/guardrails.py) + R-089 READ-контекст экрана
export interface ScreenGuardrailsLists {
  whitelist: string[];
  blacklist: string[];
}

export interface ScreenGuardrailsPatternBlock {
  block: boolean;
  patterns: string[];
}

export interface ScreenGuardrailsPolicy {
  enabled: boolean;
  unknown: 'block' | 'allow';
  apps: ScreenGuardrailsLists;
  windows: ScreenGuardrailsLists;
  system_windows: ScreenGuardrailsPatternBlock;
  sensitive: ScreenGuardrailsPatternBlock;
  redact_values: boolean;
}

export interface ScreenGuardrailsViolations {
  total: number;
  by_reason: Record<string, number>;
}

export interface ScreenGuardrailsStatusResponse {
  success: boolean;
  correlation_id: string;
  state: string;
  error?: string;
  policy_path: string;
  policy: ScreenGuardrailsPolicy;
  violations: ScreenGuardrailsViolations;
  defaults: { system_window_patterns: string[]; sensitive_patterns: string[] };
}

export interface ScreenGuardrailsViolationsResponse {
  success: boolean;
  correlation_id: string;
  counters: Record<string, number>;
  violations: unknown[];
}

export interface ScreenGuardrailsCheckVerdict {
  allowed: boolean;
  action: string | null;
  target: string | null;
  reasons: string[];
  checks: Record<string, string | null>;
  policy_enabled: boolean;
  correlation_id?: string;
}

export interface ScreenGuardrailsCheckResponse {
  success: boolean;
  correlation_id: string;
  verdict: ScreenGuardrailsCheckVerdict;
}

export interface ScreenGuardrailsPolicyResponse {
  success: boolean;
  correlation_id: string;
  policy?: ScreenGuardrailsPolicy;
  policy_path?: string;
  state?: string;
  code?: string;
  error?: string;
  errors?: string[];
}

export interface ScreenContextRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface ScreenContextWindow {
  title: string;
  class_name: string;
  process: string;
  pid: number | null;
  control_type: string;
  rect: ScreenContextRect | null;
  active?: boolean;
}

export interface ScreenContextNode {
  depth: number;
  name: string;
  automation_id: string;
  class_name: string;
  control_type: number | null;
  control_type_name?: string;
  process_id?: number | null;
  rect: ScreenContextRect | null;
  sensitive: boolean;
}

export interface ScreenContext {
  schema_version: number;
  kind: string;
  at: string;
  platform: string;
  backends: Record<string, unknown>;
  limits: Record<string, number | boolean>;
  windows: ScreenContextWindow[];
  active_window: string;
  tree: ScreenContextNode[];
  tree_truncated: boolean;
  read_only: boolean;
  elapsed_ms: number;
}

export interface ScreenContextResponse {
  success: boolean;
  correlation_id: string;
  context?: ScreenContext;
  code?: string;
  error?: string;
}

// lane22 SCREEN-UIA2 (issue #147): R-087 UIA-first actions (core/screen/uia_actions.py, vision-index -> UIA element -> coords)
export interface ScreenUiaActionSpec {
  id: string;
  permission: string;
  level: string;
  policy: string;
  schema?: unknown;
  description?: string;
  source?: string;
}

export interface ScreenUiaResolvedElement {
  name?: string;
  automation_id?: string;
  class_name?: string;
  control_type?: number | null;
  rect?: { left: number; top: number; right: number; bottom: number } | null;
  process?: string;
  score?: number;
}

export interface ScreenUiaResolution {
  backend: string | null;
  code?: string;
  point?: number[] | null;
  target?: string | null;
  needles?: string[];
  score?: number;
  element?: ScreenUiaResolvedElement | null;
  match?: ScreenIndexQueryMatch | null;
  index_match?: ScreenIndexQueryMatch | null;
  uia_available?: boolean;
}

export interface ScreenUiaActionsStatusResponse {
  success: boolean;
  correlation_id: string;
  actions: ScreenUiaActionSpec[];
  backends: Record<string, { available: boolean }>;
  index_available: boolean;
  limits: Record<string, number | boolean>;
  rate: { max_per_minute: number; recent: number; min_interval_sec: number };
  abort_set: boolean;
  autonomous: boolean;
}

export interface ScreenUiaResolveResponse {
  success: boolean;
  correlation_id: string;
  dry_run?: boolean;
  code?: string | null;
  resolution?: ScreenUiaResolution;
  error?: string;
}

export interface ScreenUiaActionResponse {
  success: boolean;
  correlation_id?: string;
  status?: string;
  code?: string;
  error?: string;
  errors?: string[];
  capability?: string;
  confirmation?: unknown;
  permission?: string;
  result?: unknown;
  action?: string;
  backend?: string;
  point?: number[] | null;
  target?: string | null;
  dry_run?: boolean;
  plan?: Record<string, unknown> | null;
  resolution?: ScreenUiaResolution | null;
  elapsed_ms?: number;
}

export interface RouterResultResponse {
  success: boolean;
  result: {
    success: boolean;
    provider: string;
    model: string;
    attempts: number;
    success_rate: number | null;
    avg_latency_ms: number | null;
    local_model_utilization_rate: number | null;
  };
  error?: string;
}

export type RouterTaskKind =
  | 'chat'
  | 'code'
  | 'reasoning'
  | 'vision'
  | 'tools'
  | 'summarize'
  | 'long_context'
  | 'stt'
  | 'tts'
  | 'screen';

export interface RouterDecision {
  model: string;
  provider: string;
  reason: string;
  latency_ms: number;
  candidates?: number;
}

export interface RouterMatrixStats {
  models: number;
  total_runs: number;
  local_runs: number;
  total_tokens: number;
  local_tokens: number;
  lookups: number;
  local_model_utilization_rate: number | null;
  vram_free_gb: number | null;
  load_error: string;
}

export interface RouterTask {
  kind: RouterTaskKind | string;
  context_tokens?: number;
  requires_vision?: boolean;
  requires_tools?: boolean;
  allow_cloud?: boolean;
}

export interface RouterTraceEntry {
  key?: string;
  provider?: string;
  model?: string;
  kind?: 'local' | 'cloud';
  score?: number;
  selected?: boolean;
  skipped?: boolean;
  why?: string;
  purposes?: string[];
}

export interface RouterTaskInfo {
  kind: string;
  required_capabilities: string[];
  label: string;
}

export interface RouterTasksOverviewEntry {
  kind: string;
  label: string;
  required_capabilities: string[];
  decision: RouterDecision;
}

export interface RouterTasksResponse {
  success: boolean;
  tasks: RouterTaskInfo[];
  policy: Record<string, unknown>;
  overview: RouterTasksOverviewEntry[];
  error?: string;
}

export interface RouterSimulateResponse {
  success: boolean;
  task: RouterTask;
  decision: RouterDecision;
  trace: RouterTraceEntry[];
  latency_ms: number;
  error?: string;
}

export interface RouterStatusResponse {
  success: boolean;
  matrix: RouterMatrixStats;
  quota: RouterQuotaRemaining[];
  metrics: { counters: Record<string, number>; gauges: Record<string, number> };
  resources?: { vram?: { supported: boolean; used_gb: number | null; total_gb: number | null } };
  error?: string;
}

export interface RouterLookupResponse {
  success: boolean;
  task: RouterTask;
  decision: RouterDecision;
  error?: string;
}

export interface RouterModelEntry {
  provider: string;
  model: string;
  name: string;
  kind: 'local' | 'cloud';
  capabilities: string[];
  purposes?: string[];
  vram_gb: number | null;
  context_tokens: number | null;
  free: boolean;
  enabled: boolean;
  attempts: number;
  successes: number;
  success_rate: number | null;
  avg_latency_ms: number | null;
}

export interface RouterQuotaResponse {
  success: boolean;
  providers: RouterQuotaRemaining[];
  error?: string;
}

export interface RouterSyncResponse {
  success: boolean;
  added: Array<{ provider: string; model: string; vram_gb?: number | null; capabilities?: string[] }>;
  probe?: { ok: boolean; count: number; error: string; latency_ms: number };
  count: number;
  models: number;
  error?: string;
}

export interface RouterQuotaRemaining {
  provider: string;
  tokens_hour: number | null;
  req_day: number | null;
  daily_cost_cap_usd: number | null;
  used_tokens_hour: number;
  used_req_day: number;
  used_cost_day_usd: number;
  free: boolean;
  hard_stopped: boolean;
  reason: string;
  limits: { tokens_hour: number | null; req_day: number | null };
  load_error?: string;
}

export interface RouterMatrixResponse {
  success: boolean;
  models: RouterModelEntry[];
  stats: RouterMatrixStats;
  error?: string;
}

export interface FailoverJournalEntry {
  ts: string;
  kind: string;
  correlation_id?: string;
  hop?: string;
  from?: string;
  to?: string | null;
  trigger?: string | null;
  tier?: string;
  status_code?: number | null;
  error_kind?: string;
  error?: string;
  attempt?: number;
  paid_enabled?: boolean;
  note?: string;
  rate_limit?: Record<string, unknown> | null;
  skipped?: string;
}

export interface FailoverAttempt {
  hop: FailoverHop;
  ok?: boolean;
  skipped?: string;
  latency_ms?: number;
  status_code?: number | null;
  kind?: string | null;
  trigger?: string | null;
  rate_limit?: Record<string, unknown> | null;
}

export type FailoverTier = 'local' | 'cloud_free' | 'cloud_paid';

export interface FailoverHop {
  provider: string;
  model: string;
  tier: FailoverTier;
  reason?: string;
  breaker?: string;
}

export interface FailoverConsent {
  enabled: boolean;
  note?: string;
  at?: string;
}

export interface FailoverExplainResponse {
  success: boolean;
  correlation_id?: string;
  task?: Record<string, unknown>;
  policy: {
    switch_trigger: string;
    switch_triggers: string[];
    adr: string;
    cooldown_sec: number;
    max_hops: number;
    paid_opt_in: boolean;
    cloud_free_enabled: boolean;
  };
  matrix_primary: unknown;
  first_hop: { provider: string; model: string; tier: FailoverTier } | null;
  chain: FailoverExplainHop[];
  excluded: Array<{ provider: string; model: string; tier: FailoverTier; reason: string }>;
  breakers: Record<string, unknown>;
  error?: string;
}

export interface FailoverMetricsResponse {
  success: boolean;
  correlation_id?: string;
  counters: Record<string, number>;
  gauges: Record<string, number>;
  events: Array<Record<string, unknown>>;
  resources?: VoiceResources;
  targets: { switch_trigger: string; max_hops: number; cooldown_sec: number };
  error?: string;
}

export interface FailoverRunResponse {
  success: boolean;
  mode?: string;
  correlation_id?: string;
  hop?: FailoverHop;
  result?: string;
  error?: string;
  exhausted?: boolean;
  hops_used?: number;
  chain_len?: number;
  attempts?: FailoverAttempt[];
  status_code?: number | null;
  kind?: string | null;
  trigger?: string | null;
}

export interface FailoverStatusResponse {
  success: boolean;
  correlation_id?: string;
  config: Record<string, unknown>;
  consent: FailoverConsent;
  chain: FailoverHop[];
  excluded_paid: Array<{ provider: string; model: string; reason?: string }>;
  breakers: Record<string, { state: string; trips: number; until: number; last_trigger?: string }>;
  quota: Record<string, unknown>;
  policy: { switch_trigger: string; cooldown_sec: number; max_hops: number };
  resources?: VoiceResources;
  error?: string;
}

export interface FailoverExplainHop {
  order: number;
  provider: string;
  model: string;
  tier: FailoverTier;
  reason?: string;
  breaker: { state: string; trips: number; until: number };
  quota: unknown;
}

export interface VibeStatus {
  runs_total: number;
  active: string[];
  max_runs: number;
  metrics: VibeMetrics;
  modes: VibeMode[];
}

export interface VibeAttempt {
  attempt: number;
  model?: string | null;
  provider?: string | null;
  ok: boolean;
  signal?: string;
  patch_id?: string;
  error?: string;
  raw_excerpt?: string;
}

export interface VibeRoute {
  model?: string | null;
  provider?: string | null;
  reason?: string;
}

export interface VibeRunsResponse {
  success: boolean;
  runs: VibeRun[];
  error?: string;
}

export interface VibeRunDetailResponse {
  success: boolean;
  run: VibeRun;
  journal: VibeJournalEntry[];
  error?: string;
}

export interface VibeRun {
  run_id: string;
  request: string;
  mode: VibeMode;
  status: VibeRunStatus;
  step: string;
  skill: { name: string; description?: string } | null;
  route: VibeRoute | null;
  attempts: VibeAttempt[];
  patch: { patch_id?: string; operations?: Array<Record<string, unknown>>; description?: string } | null;
  preview: Record<string, unknown> | null;
  self_check: Record<string, unknown> | null;
  selfcheck_full?: SelfCheckVerdict | null;
  applied: Record<string, unknown> | null;
  error: string;
  confirmation_required: boolean;
  apply_requested: boolean;
  max_iterations: number;
  created_at: string;
  updated_at: string;
  finished_at: string;
  orchestration?: unknown;
}

export type VibeMode = 'single' | 'orchestrated' | 'pipeline';  // lane36 R-111: pipeline (варианты → self-check → judge)

export type VibeRunStatus =
  | 'running'
  | 'preview_ready'
  | 'applied'
  | 'apply_failed'
  | 'failed'
  | 'escalated'
  | 'cancelled';

export interface VibeJournalEntry {
  ts?: string;
  kind?: string;
  run_id?: string;
  [key: string]: unknown;
}

export interface VibeRunResponse {
  success: boolean;
  run?: VibeRun;
  code?: string;
  error?: string;
  escalated?: boolean;
  attempts?: number;
  confirmation_id?: string;
  expires_in?: number;
  critical_targets?: string[];
  already_applied?: boolean;
}

export interface VibeMetrics {
  counters: Record<string, number>;
  vibe_first_iteration_success_rate: number | null;
  target_first_iteration_success: number;
}

export interface VibeStatusResponse {
  success: boolean;
  status: VibeStatus;
  correlation_id?: string;
  error?: string;
}

export interface VibeMetricsResponse {
  success: boolean;
  metrics: VibeMetrics;
  error?: string;
}

export interface ObsVibeMetrics {
  available: boolean;
  error: string;
  counters: Record<string, number>;
  runs_total: number;
  runs_success: number;
  applied: number;
  escalations: number;
  cancelled: number;
  heal_retries: number;
  first_iteration_success: number;
  first_iteration_success_rate: number | null;
  success_rate: number | null;
  avg_run_duration_sec: number | null;
  last_run_duration_sec: number | null;
  tokens_total: number;
  cost_usd_total: number;
}

export interface ObsMetricsResponse {
  success: boolean;
  correlation_id: string;
  metrics: {
    uptime_sec: number;
    events: { total: number; kept: number; retention: { max_events: number; max_age_sec: number } };
    counters: Record<string, number>;
    gauges: Record<string, number>;
    runs_kept: number;
    runs_recent: Array<Record<string, unknown>>;
    resources: {
      ram: { supported: boolean; used_gb: number | null; total_gb: number | null };
      vram: { supported: boolean; used_gb: number | null; total_gb: number | null; gpus?: number };
      platform: string;
      sampled_at: string;
    };
    vibe: ObsVibeMetrics;
  };
}

export interface VibeJournalResponse {
  success: boolean;
  journal: VibeJournalEntry[];
  error?: string;
}

export type VibeAutoCycleStatus =
  | 'running'
  | 'awaiting_confirmation'
  | 'done'
  | 'failed'
  | 'killed'
  | 'limit_reached';

export type VibeAutoStepStatus =
  | 'pending'
  | 'running'
  | 'done'
  | 'failed'
  | 'awaiting_confirmation';

export interface VibeAutoStep {
  index: number;
  task: string;
  status: VibeAutoStepStatus;
  run_id?: string;
  error?: string;
}

export interface VibeAutoLimits {
  max_tasks: number;
  max_hours: number;
  max_tasks_per_hour: number;
}

export interface VibeAutoCycle {
  cycle_id: string;
  task: string;
  mode: VibeMode;
  apply: boolean;
  council: boolean;
  status: VibeAutoCycleStatus;
  step: string;
  plan: VibeAutoStep[];
  current: number;
  limits: VibeAutoLimits;
  counters: Record<string, number>;
  kill_switch: boolean;
  error: string;
  created_at: string;
  updated_at: string;
  finished_at: string;
}

export interface VibeAutoMetrics {
  counters: Record<string, number>;
  auto_loop_tasks_per_hour: number;
  limits: VibeAutoLimits;
  global_kill: boolean;
}

export interface VibeAutoStatus {
  cycles_total: number;
  active: string[];
  max_cycles: number;
  checkpoints: number;
  metrics: VibeAutoMetrics;
  statuses: VibeAutoCycleStatus[];
}

export interface VibeAutoStatusResponse {
  success: boolean;
  status: VibeAutoStatus;
  correlation_id?: string;
  error?: string;
}

export interface VibeAutoCyclesResponse {
  success: boolean;
  cycles: VibeAutoCycle[];
  error?: string;
}

export interface VibeAutoCycleDetailResponse {
  success: boolean;
  cycle: VibeAutoCycle;
  journal: VibeJournalEntry[];
  checkpoint?: { run_id: string; step?: string; saved_at?: string; error?: string } | null;
  error?: string;
}

export interface VibeAutoJournalResponse {
  success: boolean;
  journal: VibeJournalEntry[];
  error?: string;
}

export interface VibeAutoMetricsResponse {
  success: boolean;
  metrics: VibeAutoMetrics;
  error?: string;
}

export interface VibeAutoStartResponse {
  success: boolean;
  cycle?: VibeAutoCycle;
  background?: boolean;
  code?: string;
  reason?: string;
  run_id?: string;
  error?: string;
}

export interface VibeAutoActionResponse {
  success: boolean;
  cycle?: VibeAutoCycle;
  killed?: number;
  code?: string;
  error?: string;
}

export interface SandboxRuntimeInfo {
  platform: string;
  sandbox: string;
  available: boolean;
  detail: Record<string, unknown>;
  checked_at?: string;
}

export interface SandboxWorkerPolicy {
  enabled: boolean;
  network?: string[];
  files?: string[];
}

export interface SandboxPolicyData {
  network: string[];
  files: string[];
  trusted_signers: string[];
  enforce: boolean;
  workers: Record<string, SandboxWorkerPolicy>;
}

export interface SandboxStatusResponse {
  success: boolean;
  correlation_id?: string;
  runtime: SandboxRuntimeInfo;
  policy: SandboxPolicyData;
  counters: Record<string, number>;
  resources?: unknown;
  targets?: { metric: string };
  error?: string;
}

export interface SandboxViolation {
  ts: string;
  kind: string;
  target: string;
  detail: string;
  correlation_id?: string;
}

export interface SandboxVerifyResult {
  ok: boolean;
  reason: string;
  signer: string;
  hash: string;
}

export interface SandboxVerifyResponse {
  success: boolean;
  correlation_id?: string;
  verification: SandboxVerifyResult;
  error?: string;
}

export interface SandboxCheckResponse {
  success: boolean;
  correlation_id?: string;
  kind: string;
  target: string;
  allowed: boolean;
  policy_enforce?: boolean;
  error?: string;
}

export interface SandboxAllowResponse {
  success: boolean;
  status?: string;
  correlation_id?: string;
  confirmation?: { id: string; expires_in?: number };
  policy?: SandboxPolicyData;
  code?: string;
  error?: string;
}

// lane19 QUOTA-AUDIT (R-090 / QUOTA-01, issue #144): аудит лимитов/ошибок провайдеров
// (единый разбор 429/401/402/quota/rate-limit из HTTP-ответов; fail-closed: unknown != quota)
export type QuotaErrorClass = 'quota_exhausted' | 'auth_failed' | 'rate_limited' | 'server_error' | 'unknown';

export interface QuotaAuditWindow {
  date?: string | null;
  week?: string | null;
  total: number;
  quota_events: number;
  by_class: Record<string, number>;
}

export interface QuotaAuditLast {
  ts: number;
  class: QuotaErrorClass;
  status_code: number | null;
  is_quota: boolean;
  retry_after_sec: number | null;
  source: string;
  detail: string;
}

export interface ProviderQuotaAudit {
  provider: string;
  total: number;
  by_class: Record<string, number>;
  sources: Record<string, number>;
  last: QuotaAuditLast | null;
  day: QuotaAuditWindow;
  week: QuotaAuditWindow;
  load_error?: string;
}

export interface ProviderQuotaRemaining {
  provider: string;
  tokens_hour?: number | null;
  req_day?: number | null;
  daily_cost_cap_usd?: number | null;
  used_tokens_hour?: number;
  used_req_day?: number;
  used_cost_day_usd?: number;
  free?: boolean;
  hard_stopped?: boolean;
  reason?: string;
  limits?: { tokens_hour?: number | null; req_day?: number | null };
  load_error?: string;
}

export interface ProviderAvailability {
  id: string;
  kind: string;
  base_url?: string;
  enabled?: boolean;
  api_key_configured?: boolean;
  quota?: { tokens_hour?: number | null; req_day?: number | null; free?: boolean } | null;
  status?: string;
  remaining?: ProviderQuotaRemaining | null;
}

export interface ProvidersAvailability {
  success: boolean;
  policy?: { allow_cloud?: boolean; no_cloud?: boolean | null };
  cloud?: ProviderAvailability[];
  local_engines?: { id: string; kind: string; binary?: boolean; base_url?: string }[];
  error?: string;
}

export interface ProvidersQuotaAuditResponse {
  success: boolean;
  audit: ProviderQuotaAudit[];
  generated_at?: string;
  error?: string;
}

export interface ProviderProfileRowWithAudit extends ProviderProfileRow {
  quota_audit?: ProviderQuotaAudit | null;
}

export interface ProvidersProfileSnapshotWithAudit extends ProvidersProfileSnapshot {
  providers: ProviderProfileRowWithAudit[];
  quota_audit?: ProviderQuotaAudit[];
}

// === Voice lane27 OFFLINE-VOICE (§9.1, issue #157, волна 5): R-107 local ASR + R-108 local TTS — /api/voice/local/* (api/routes_voice_local.py) ===

export interface VoiceLocalModelEntry {
  id: string;
  kind: string;
  model?: string;
  repo?: string;
  url?: string;
  config_url?: string;
  language?: string;
  quality?: string;
  vram_gb?: number | null;
  file?: string;
  installed: boolean;
  bytes: number;
  path?: string;
}

export interface VoiceLocalProgress {
  state: string;
  bytes?: number;
  total?: number | null;
  error?: string;
  updated_at?: number;
  [key: string]: unknown;
}

export interface VoiceLocalProviders {
  asr: string[];
  tts: string[];
  tts_voices: Array<{ id: string; installed: boolean }>;
}

export interface VoiceLocalStatusResponse {
  success: boolean;
  correlation_id?: string;
  backends: Record<string, VoiceBackendInfo>;
  providers: VoiceLocalProviders;
  models: VoiceLocalModelEntry[];
  progress: Record<string, VoiceLocalProgress>;
  resources: VoiceResources;
  config: Record<string, unknown>;
  error?: string;
}

export interface VoiceLocalModelsResponse {
  success: boolean;
  correlation_id?: string;
  catalog: Record<string, unknown>;
  models: VoiceLocalModelEntry[];
  error?: string;
}

export interface VoiceLocalDownloadResponse {
  success: boolean;
  code?: string;
  error?: string;
  correlation_id?: string;
  kind?: string;
  id?: string;
  downloaded?: boolean;
  already_installed?: boolean;
  installed?: boolean;
  backend?: string;
  path?: string;
  bytes?: number;
}

// lane28 MODEL-MGMT (issue #158, §9.1): R-095 Local Model Manager + R-097 bench + R-098 VRAM-advisor
export interface ManagerJob {
  id: string;
  kind: 'download' | 'import-ollama' | string;
  repo_id: string | null;
  filename: string | null;
  name: string | null;
  revision: string;
  status: 'queued' | 'downloading' | 'done' | 'cancelled' | 'error' | 'interrupted' | string;
  progress: number;
  bytes_done: number;
  bytes_total: number | null;
  started_at: string;
  finished_at: string | null;
  error: string;
  path: string | null;
  size_gb: number | null;
  sha256: string | null;
}

export interface ManagerCacheFile {
  repo_id: string;
  filename: string;
  path: string;
  size_gb: number;
  sha256: string;
  revision: string;
  added_at: string;
}

export interface ManagerView {
  cache: { files: ManagerCacheFile[]; partials: { path: string; size_gb: number }[]; total_gb: number };
  jobs: ManagerJob[];
  stats: { jobs: number; by_status: Record<string, number>; files: number; cache_gb: number; cache_dir: string; load_error: string };
}

export interface BenchFixture {
  id: string;
  label: string;
  prompt: string;
  max_tokens: number;
  temperature: number;
}

export interface BenchHistoryEntry {
  ts: string;
  provider: string;
  model: string;
  fixture_id: string;
  prompt_sha256: string;
  base_url: string;
  ok: boolean;
  ttft_sec: number | null;
  elapsed_sec: number | null;
  tokens: number;
  tps: number | null;
  finish_reason: string;
  error: string;
}

export interface BenchView {
  fixtures: BenchFixture[];
  history: BenchHistoryEntry[];
  load_error: string;
}

export interface AdvisorModelInfo {
  size_gb: number | null;
  params_b: number | null;
  quant: string | null;
  weights_gb: number | null;
  layers: number | null;
  hidden: number | null;
  context_tokens: number;
  kv_gb: number | null;
}

export interface AdvisorRecommendation {
  ok: boolean;
  model: AdvisorModelInfo;
  vram: { supported: boolean | null; free_gb: number | null; total_gb: number | null };
  reserve_gb: number;
  claims_gb: number;
  n_gpu_layers: number | null;
  max_layers: number | null;
  mode: 'full' | 'partial' | 'cpu' | 'unknown' | string;
  fits: boolean | null;
  est_vram_gb: number | null;
  layer_gb: number | null;
  budget_gb: number | null;
  launch: { n_gpu_layers: number; n_ctx: number } | null;
  reason: string;
  source?: { provider?: string; model?: string; from_registry: boolean };
}

export interface AdvisorOverview {
  vram: { supported: boolean; used_gb: number | null; total_gb: number | null; free_gb: number | null; gpus: number };
  claims_gb: number;
  reserve_gb: number;
  context_tokens_default: number;
  policy: string;
}

export interface PrivacyStatus {
  success?: boolean;
  privacy_mode: boolean;
  storage_state: string;
  external_calls: 'blocked' | 'allowed';
  redaction: string;
  scope?: string[];
  updated_at: string;
  note?: string;
  error?: string;
  state_file?: string;
  correlation_id?: string;
}

// lane30 CONTEXT (R-113 / CTX-01, issue #160, волна 6): кураторские профили контекста — в промпт только нужные файлы/доки
export type ContextTier = 0 | 1 | 2; // 0 = продуктовые доки (ROADMAP/HANDOFF/...), 1 = код, 2 = остальное

export interface ContextProfileInfo {
  name: string;
  description: string;
  max_tokens: number;
  patterns: string[];
  is_current: boolean;
}

export interface ContextFileEntry {
  path: string;
  tier: ContextTier;
  score: number;
  chars: number;
  tokens: number;
  included: boolean;
  truncated: boolean;
  reason?: string;
}

export interface ContextPreview {
  read_only: boolean;
  profile: string;
  current: string;
  max_tokens: number;
  total_tokens: number;
  files: ContextFileEntry[];
  dropped: number;
}

export interface ContextProfilesResponse {
  success: boolean;
  profiles: ContextProfileInfo[];
  current?: string;
  correlation_id?: string;
  error?: string;
}

export interface ContextPreviewResponse {
  success: boolean;
  preview?: ContextPreview;
  correlation_id?: string;
  code?: string;
  error?: string;
}

export interface ContextBuildResponse {
  success: boolean;
  read_only?: boolean;
  profile?: string;
  max_tokens?: number;
  files?: ContextFileEntry[];
  chars?: number;
  tokens?: number;
  context?: string;
  correlation_id?: string;
  code?: string;
  error?: string;
}

export interface ContextSetProfileRequest {
  profile: string;
}

export interface ContextSetProfileResponse {
  success: boolean;
  profile?: string;
  preview?: ContextPreview;
  correlation_id?: string;
  code?: string;
  error?: string;
}

// lane31 RAG-DOCS (§9.1 R-115 / ECOS-02, issue #161): локальный RAG по docs/ (embeddings-индекс в data/rag/, gitignored)
export interface RagIndexStatus {
  exists: boolean;
  docs: number;
  chunks: number;
  model?: string;
  dim?: number;
  updated_at?: string;
  size_bytes?: number;
  path?: string;
  load_error?: string;
}

export interface RagSearchResult {
  doc: string;
  chunk: number;
  score: number;
  text: string;
}

export interface RagSearchResponse {
  success: boolean;
  query?: string;
  k?: number;
  results?: RagSearchResult[];
  index_ready?: boolean;
  index?: RagIndexStatus;
  hint?: string;
  error?: string;
  code?: string;
}

export interface RagStatusResponse {
  success: boolean;
  index?: RagIndexStatus;
  embed_model?: string;
  embed_provider?: string;
  error?: string;
  code?: string;
}

export interface RagReindexResponse {
  success: boolean;
  docs?: number;
  chunks?: number;
  embedded?: number;
  reused?: number;
  removed_docs?: number;
  model?: string;
  dim?: number;
  duration_ms?: number;
  error?: string;
  code?: string;
}

// R-127 · OPS-01 (lane33, issue #163): read-only doctor-отчёт — GET /api/doctor (core/doctor.py)
export type DoctorStatus = 'ok' | 'warn' | 'error';

export interface DoctorCheck {
  id: string;
  name: string;
  status: DoctorStatus;
  detail: string;
  recommendation: string;
}

export interface DoctorReport {
  success: boolean;
  tool: 'doctor';
  read_only: boolean;
  app_version: string;
  platform: string;
  base: string;
  generated_at: string;
  duration_ms: number;
  time_budget_ms: number;
  overall: DoctorStatus;
  counts: Record<DoctorStatus, number>;
  checks: DoctorCheck[];
}

// lane32 LLAMACPP (R-073, issue #162) — llama.cpp провайдер (порт 8090)
export interface LlamaCppHealth {
  ok: boolean;
  models: string[];
  latency_ms?: number;
  error?: string;
}

export interface LlamaCppStatus {
  provider: 'llamacpp';
  base_url: string;
  port: number;
  running: boolean;
  pid: number | null;
  model: string | null;
  model_path: string | null;
  claim_id: string | null;
  started_at: number | null;
  health: LlamaCppHealth;
}

export interface LlamaCppStartResult {
  ok: boolean;
  pid?: number;
  model?: string;
  port?: number;
  n_gpu_layers?: number;
  vram_gb?: number;
  claim_id?: string | null;
  hot_swap?: boolean;
  restarted?: boolean;
  previous_model?: string | null;
}

export interface LlamaCppChatResult {
  ok: boolean;
  content?: string;
  model?: string;
  usage?: Record<string, number>;
}

// lane26 SELF-CHECK (R-092, issue #156) — verdict self-check в изолированной песочнице
export interface SelfCheckVerdict {
  success: boolean;
  verdict: 'pass' | 'fail';
  reasons: string[];
  checks: Record<string, unknown>;
  duration_ms: number;
  max_duration_ms?: number;
  never_run?: boolean;
}

export interface SelfCheckStatusResponse {
  success: boolean;
  selfcheck: SelfCheckVerdict;
  limits: Record<string, unknown>;
}

export interface SelfCheckRunResponse {
  success: boolean;
  run_id: string;
  selfcheck: SelfCheckVerdict;
}

// lane36 R-111: pipeline-ответ (multi-model → self-check → judge)
export interface VibePipelineVariant {
  model?: string;
  provider?: string;
  ok: boolean;
  error?: string;
  selfcheck?: { verdict?: string; reasons?: string[] } | null;
}

export interface VibePipelineSubtask {
  subtask: string;
  index: number;
  ok: boolean;
  winner?: { model?: string; provider?: string };
  error?: string;
  variants?: VibePipelineVariant[];
}

export interface VibePipelineResponse {
  success: boolean;
  code?: string;
  error?: string;
  subtasks?: VibePipelineSubtask[];
  patch?: { patch_id?: string; operations?: Array<Record<string, unknown>>; description?: string } | null;
}

// lane34 R-096: единый Inference Router — route() envelope sse-v1 + no-cloud toggle
export interface RouterRouteResponse {
  success: boolean;
  envelope: 'sse-v1';
  type: 'router.decision';
  task: { kind: string };
  decision: RouterDecision;
  required_capabilities: string[];
  allow_cloud: boolean | null;
  allow_cloud_effective: boolean;
  local_first: boolean;
  profile?: string | null;
}

export interface RouterEnvelopeSpecResponse {
  success: boolean;
  envelope: string;
  example: string;

}

// lane37: R-117 local health, R-118 router policy, R-120 skill run
export interface LocalEngineHealth {
  provider: string;
  ok: boolean;
  models: string[];
  latency_ms: number;
  base_url: string;
  error?: string;
}

export interface LocalHealthResponse {
  success: boolean;
  ok: boolean;
  engines: LocalEngineHealth[];
  summary: { online: number; total: number; models: number; providers_online: string[] };
  recommendations?: string[];
}

export interface RouterPolicy {
  schema: number;
  preferred_provider_by_kind: Record<string, string>;
  max_vram_gb: number | null;
  no_cloud: boolean | null;
  active_profile: string | null;
  updated_at: number | null;
}

export interface RouterPolicyResponse {
  success: boolean;
  policy: RouterPolicy;
}

export type RouterProfileId = 'private' | 'balanced' | 'vibe_coding';

export interface RouterProfile {
  id: RouterProfileId | string;
  label: string;
  description: string;
  no_cloud: boolean;
  allow_cloud: boolean;
  chain: string[];
  preferred_provider_by_kind: Record<string, string>;
}

export interface RouterProfilesResponse {
  success: boolean;
  profiles: RouterProfile[];
  active: string | null;
  policy: RouterPolicy;
}

export interface RouterProfileSelectResponse {
  success: boolean;
  code?: string;
  error?: string;
  confirmation_id?: string;
  expires_in?: number;
  profile?: string;
  active?: string | null;
  policy?: RouterPolicy;
}

export interface SkillRunResponse {
  success: boolean;
  ok?: boolean;
  skill?: string;
  output?: Record<string, unknown>;
  error?: string;
  code?: string;
}

export interface DomainStatusResponse {
  success: boolean;
  domain?: string;
  correlation_id?: string;
  generated_at?: string;
  error?: string;
  [key: string]: unknown;
}

// lane48 R-171 QUOTA-LEDGER (issue #197, Wave 9 §9.4): SQLite-леджер data/quota/ledger.db —
// usage(provider, model, window, used_tokens, used_requests, reset_at) + cooldowns (429/Retry-After);
// REST GET /api/quota/summary, GET /api/quota/ledger, POST /api/quota/reset (origin-guard + single-use token)
export interface QuotaLedgerRow {
  provider: string;
  model: string;
  window: string; // 'minute' | 'day' | 'week'
  used_tokens: number;
  used_requests: number;
  reset_at: number;
  updated_at: number;
}

export interface QuotaLedgerCooldown {
  provider: string;
  model: string;
  until_ts: number;
  reason: string;
  hits: number;
  updated_at: number;
}

export interface QuotaLimits {
  day_tokens: number | null;
  day_requests: number | null;
  per_provider: Record<string, { day_tokens?: number | null; day_requests?: number | null }>;
}

export interface QuotaSummaryWindow {
  used_tokens: number;
  used_requests: number;
  reset_at: number;
}

export interface QuotaSummaryEntry {
  provider: string;
  model: string;
  windows: Record<string, QuotaSummaryWindow>;
  cooldown_until: number | null;
  cooldown_active: boolean;
  cooldown_reason: string;
}

export interface QuotaSummaryProvider {
  provider: string;
  used_tokens_day: number;
  used_requests_day: number;
  day_tokens_limit: number | null;
  day_requests_limit: number | null;
  remaining_day_tokens: number | null;
  remaining_day_requests: number | null;
  hard_stopped: boolean;
  reason: string;
  cooldown_until: number | null;
  cooldown_active: boolean;
}

export interface QuotaSummaryResponse {
  success: boolean;
  status: 'OK' | 'UNAVAILABLE';
  correlation_id?: string;
  generated_at?: string;
  limits: QuotaLimits;
  entries: QuotaSummaryEntry[];
  providers: QuotaSummaryProvider[];
  cooldowns: QuotaLedgerCooldown[];
  error?: string;
}

export interface QuotaLedgerResponse {
  success: boolean;
  status: 'OK' | 'UNAVAILABLE';
  correlation_id?: string;
  rows: QuotaLedgerRow[];
  cooldowns: QuotaLedgerCooldown[];
  count: number;
  error?: string;
}

export interface QuotaResetResponse {
  success: boolean;
  code?: string; // confirmation_required | confirmation_invalid | unavailable
  operation?: string;
  confirmation_id?: string;
  ttl_sec?: number;
  params?: { provider: string; model: string };
  reset?: { ok: boolean; provider: string; model: string; deleted_usage: number; deleted_cooldowns: number };
  correlation_id?: string;
  error?: string;
}

// lane51 R-179 (issue #200, §9.4): OBS-DASHBOARD — read-only GET /api/obs/summary (append-only)
export type ObsSummaryStatus = 'OK' | 'DEGRADED' | 'UNAVAILABLE';

export interface ObsAlert {
  name: string;
  metric: string;
  op: string;
  threshold: number;
  value: number;
  severity: 'info' | 'warn' | 'critical';
}

export interface ObsAlertsResponse {
  success: boolean;
  ok?: boolean;
  active?: ObsAlert[];
  checked?: number;
  at?: number;
  rules?: unknown[];
  error?: string;
}

export interface ObsSummaryMetric {
  metric: string;
  value: number | null;
  op: 'le' | 'ge';
  threshold: number;
  ok: boolean | null;
}

export interface ObsSummaryDomain {
  domain: string;
  status: ObsSummaryStatus;
  targets: Record<string, number>;
  metrics: ObsSummaryMetric[];
  detail: Record<string, unknown>;
  error?: string;
}

export interface ObsSummaryResponse {
  success: boolean;
  correlation_id: string;
  generated_at?: string;
  status: ObsSummaryStatus;
  domains: Record<string, ObsSummaryDomain>;
  vibe: { status: ObsSummaryStatus; available?: boolean; error?: string; [key: string]: unknown };
  alerts: { status: ObsSummaryStatus; active: Array<Record<string, unknown>>; checked?: number; [key: string]: unknown };
  quotas?: Record<string, unknown>;
  error?: string;
}

// lane57: R-178 MEMORY-PERSONA (issue #206) — профили памяти агента, export/import, TTL
export interface MemoryProfile {
  id: string;
  name: string;
  persona: string;
  prefs: Record<string, unknown>;
  styles: Record<string, unknown>;
  created: number;
  updated: number;
  is_active: boolean;
}

export interface MemoryFact {
  id: string;
  text: string;
  tags: string[];
  ts: number;
  ttl?: number | null;
  expires_at?: number | null;
}

export interface MemoryPersona {
  ok: boolean;
  state?: string;
  session_id: string;
  profile_id: string;
  name: string;
  persona: string;
  prefs: Record<string, unknown>;
  styles: Record<string, unknown>;
  prompt: string;
}

export interface MemoryProfilesResponse {
  success: boolean;
  state: string;
  error?: string;
  profiles: MemoryProfile[];
  active_session: string;
  active_profile: string;
  default_profile: string;
  persona?: MemoryPersona;
  correlation_id?: string;
}

export interface MemoryExportPayload {
  format: string;
  version: number;
  exported_at: number | string;
  profiles: MemoryProfile[];
  facts: MemoryFact[];
}

export interface MemoryExportResponse {
  success: boolean;
  ok?: boolean;
  export?: MemoryExportPayload;
  bytes?: number;
  redacted?: number;
  privacy_mode?: boolean;
  scope?: string;
  state?: string;
  error?: string;
  correlation_id?: string;
}

export interface MemoryConfirmation {
  id: string;
  plugin: string;
  capability: string;
  permission: string;
  policy: string;
  created: number;
  expires_in: number;
}

export interface MemoryProfileWriteResponse {
  success: boolean;
  status?: string;
  code?: string;
  error?: string;
  confirmation?: MemoryConfirmation;
  profile?: MemoryProfile;
  correlation_id?: string;
}

export interface MemoryImportResponse {
  success: boolean;
  status?: string;
  code?: string;
  error?: string;
  ok?: boolean;
  imported_profiles?: number;
  imported_facts?: number;
  skipped?: number;
  confirmation?: MemoryConfirmation;
  correlation_id?: string;
}

export interface MemoryForgetResponse {
  success: boolean;
  status?: string;
  code?: string;
  error?: string;
  ok?: boolean;
  removed?: number | string;
  confirmation?: MemoryConfirmation;
  correlation_id?: string;
}
