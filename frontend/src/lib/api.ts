export const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const APP_DISPLAY_NAME =
  process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

export interface Project {
  id: string;
  name: string;
  description: string;
  status: string;
  turn_director_provider_connection_id?: string | null;
  turn_director_model_id?: string | null;
  response_style?: "warm" | "direct" | "detailed" | string;
  git_repo_url?: string | null;
  git_default_branch?: string;
  git_local_path?: string | null;
}

export interface WorktreeItem {
  id: string;
  project_id: string;
  agent_id: string;
  agent_slug?: string | null;
  conversation_id?: string | null;
  run_id?: string | null;
  branch_name: string;
  worktree_path: string;
  base_branch: string;
  status: string;
  change_summary?: string | null;
  diff_stat?: string | null;
  files_changed: string[];
  created_at: string;
  updated_at: string;
}

export interface HandoffRuleItem {
  id: string;
  project_id: string;
  conversation_id: string | null;
  name: string;
  source_agent_id: string;
  target_agent_id: string;
  condition_type: "always" | "keyword_match" | "approved" | "on_changes" | string;
  condition_value: string;
  prompt_template: string;
  requires_approval: boolean;
  is_enabled: boolean;
  priority: number;
}

export interface ActiveInboxData {
  total_pending: number;
  approvals: Array<{
    id: string;
    project_id: string;
    project_name: string;
    run_id: string;
    agent_id: string;
    agent_slug: string;
    tool_name: string;
    action_name: string;
    risk_level: string;
    args_sha256: string;
    redacted_args_json: Record<string, unknown>;
    created_at: string;
  }>;
  human_input_tasks: Array<{
    id: string;
    project_id: string;
    project_name: string;
    title: string;
    question_prompt: string;
    priority: string;
    created_at: string;
  }>;
  ready_worktrees: Array<{
    id: string;
    project_id: string;
    project_name: string;
    agent_id: string;
    agent_slug: string;
    branch_name: string;
    change_summary: string;
    files_changed: string[];
    updated_at: string;
  }>;
}

export interface GlobalSearchResult {
  kind: "conversation" | "message" | "room_memory" | "board_note" | "worktree" | string;
  id: string;
  project_id: string;
  project_name: string;
  conversation_id: string | null;
  title: string;
  snippet: string;
  created_at: string;
}

export interface AgentProfile {
  id: string;
  project_id: string;
  slug: string;
  name: string;
  description: string;
  avatar_color: string;
  avatar_shape?: "circle" | "rounded" | "hexagon" | "shield" | "diamond" | string;
  system_instructions: string;
  provider_connection_id: string | null;
  model_id: string;
  talker_model_id: string | null;
  daily_token_budget: number | null;
  max_steps: number;
  is_enabled: boolean;
  queue_paused?: boolean;
  queued_count?: number;
  observable_status: string;
  config_json?: Record<string, unknown>;
}

export interface AgentQueueItem {
  run_id: string;
  job_id: string | null;
  conversation_id: string | null;
  trigger_type: string;
  status: string;
  priority: number;
  preview: string;
  created_at: string;
}

export interface AgentQueueOut {
  agent_id: string;
  paused: boolean;
  running_run: AgentRunItem | null;
  queued_items: AgentQueueItem[];
}

export interface AgentPresetItem {
  slug: string;
  name: string;
  description: string;
  system_instructions: string;
  recommended_tools: string[];
  skill_filename: string;
}

export interface ConversationContextStatus {
  conversation_id: string;
  estimated_tokens: number;
  context_window_tokens: number;
  usage_percent: number;
  unsummarized_messages: number;
  summary_version: number;
  has_cli_session: boolean;
}

export interface ConversationCompactResult {
  compacted: boolean;
  summary_version: number;
  rotated_cli_sessions: number;
}

export interface AgentEpisodicNoteItem {
  id: string;
  project_id: string;
  agent_id: string;
  date_key: string;
  summary_md: string;
  source_run_ids_json: string[];
  created_at: string;
  updated_at: string;
}

export interface AgentMemoryItem {
  id: string;
  agent_id: string;
  key: string;
  content: string;
  status: string;
  source: string;
  proposed_by_run_id: string | null;
  updated_at: string;
}

export interface ToolPermissionItem {
  id: string;
  project_id: string;
  agent_id: string;
  tool_name: string;
  action_name: string;
  policy: string;
  constraints_json: Record<string, unknown>;
}

export interface DiscoveredMcpTool {
  tool_name: string;
  action_name: string;
  full_name: string;
  description: string;
  input_schema?: Record<string, unknown>;
}

export interface Conversation {
  id: string;
  project_id: string;
  type: string;
  title: string;
  instructions?: string;
  chat_mode?: "natural" | "guided_debate" | string;
  coordinator_agent_id: string | null;
  allow_agent_to_agent?: boolean;
  max_agent_hops?: number;
  participant_agent_ids: string[];
  summary_text?: string | null;
  summary_through_message_id?: string | null;
  summary_version?: number;
  summary_through_sequence?: number;
}

export interface ConversationMemoryItem {
  id: string;
  conversation_id: string;
  content: string;
  author_type: string;
  author_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentRunItem {
  id: string;
  agent_id: string;
  conversation_id: string | null;
  parent_run_id: string | null;
  correlation_id: string;
  depth: number;
  status: string;
  trigger_type: string;
  step_count: number;
  created_at: string;
}

export interface PostMessageResult {
  message: ChatMessage;
  enqueued_run_ids: string[];
  routing_reason: string;
  mentioned_slugs: string[];
  ignored_mentions: string[];
}

export interface TaskItem {
  id: string;
  project_id: string;
  title: string;
  description: string;
  task_type: string;
  status: string;
  priority: string;
  assigned_agent_id: string | null;
  run_id: string | null;
  requires_human: boolean;
  question_prompt: string | null;
  human_response: string | null;
  created_at: string;
}

export interface BoardNoteItem {
  id: string;
  project_id: string;
  kind: string;
  title: string;
  content: string;
  author_type: string;
  author_id: string | null;
  run_id: string | null;
  created_at: string;
}

export interface ActivityRunSummary {
  id: string;
  agent_id: string;
  conversation_id?: string | null;
  parent_run_id: string | null;
  depth: number;
  status: string;
  trigger_type: string;
  fast_mode?: boolean;
  step_count: number;
  input_tokens: number;
  output_tokens: number;
  cached_input_tokens?: number;
  reasoning_tokens?: number;
  ttft_ms?: number | null;
  error_message: string | null;
  created_at: string;
  tool_executions: Array<{
    id: string;
    tool: string;
    risk_level: string;
    status: string;
    duration_ms: number | null;
    error_message: string | null;
    args_preview?: string | null;
  }>;
}

export interface ProjectMetrics {
  total_runs: number;
  completed_runs: number;
  failed_runs: number;
  cancelled_runs: number;
  awaiting_human_runs: number;
  delegated_runs: number;
  succeeded_tool_calls: number;
  permission_denied_tool_calls: number;
  failed_tool_calls: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cached_input_tokens?: number;
  total_reasoning_tokens?: number;
  cache_hit_ratio?: number;
  avg_duration_ms: number | null;
  avg_ttft_ms?: number | null;
}

export interface SecretItem {
  id: string;
  project_id: string | null;
  name: string;
  kind: string;
  created_at: string;
}

export interface ProviderItem {
  id: string;
  project_id: string | null;
  name: string;
  provider_type: string;
  base_url: string;
  credential_id: string | null;
  is_enabled: boolean;
}

export interface ProviderModelItem {
  id: string;
  owned_by?: string | null;
}

export interface LocalProviderDiscoveryItem {
  name: string;
  provider_type: string;
  base_url: string;
  models: string[];
  reachable: boolean;
  source: string;
}

export interface SkillPackItem {
  id: string;
  project_id: string | null;
  slug: string;
  name: string;
  description: string;
  source_type: string;
  source_url: string | null;
  content_md: string;
  metadata_json: Record<string, unknown>;
  is_enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgentSkillLinkItem {
  id: string;
  agent_id: string;
  skill_id: string;
  load_mode: "always" | "on_demand" | string;
  slug: string;
  name: string;
  description: string;
  source_type: string;
  is_enabled: boolean;
}

export interface ToolCatalogItem {
  tool_name: string;
  action_name: string;
  full_name: string;
  description: string;
  risk_level: string;
}

export interface McpServerItem {
  id: string;
  project_id: string | null;
  name: string;
  transport: string;
  url: string | null;
  command?: string | null;
  args_json?: string[];
  env_json?: Record<string, string>;
  env_secret_refs_json?: Record<string, string>;
  credential_id: string | null;
  is_enabled: boolean;
}

export interface VoiceSessionItem {
  id: string;
  project_id: string;
  conversation_id: string;
  room_name: string;
  status: string;
  participant_agent_ids: string[];
  active_speaker_agent_id: string | null;
  livekit_url: string;
  access_token: string | null;
  mode: string;
  started_at: string;
  ended_at: string | null;
}

export interface RoutineItem {
  id: string;
  project_id: string;
  agent_id: string;
  name: string;
  instruction: string;
  schedule_type?: "interval" | "cron" | "once" | string;
  interval_minutes: number;
  cron_expression?: string | null;
  timezone?: string;
  run_at?: string | null;
  disable_after_run?: boolean;
  fast_mode?: boolean;
  is_enabled: boolean;
  consecutive_failures: number;
  max_consecutive_failures: number;
  execution_count?: number;
  next_run_at: string;
  last_status: string | null;
}

export interface GlobalRoutineItem {
  id: string;
  name: string;
  instruction: string;
  schedule_type?: "interval" | "cron" | string;
  interval_minutes: number;
  cron_expression?: string | null;
  timezone?: string;
  max_consecutive_failures: number;
  fast_mode?: boolean;
  created_at: string;
  updated_at: string;
}

export interface SandboxFileItem {
  path: string;
  name: string;
  directory: string;
  extension: string;
  size_bytes: number;
  modified_at: string;
  previewable: boolean;
  is_report: boolean;
  is_instruction?: boolean;
}

export interface SandboxFileContent {
  path: string;
  name: string;
  extension: string;
  size_bytes: number;
  modified_at: string;
  content: string;
  truncated: boolean;
}

export interface MessageAttachment {
  path: string;
  name: string;
  size_bytes: number;
  mime_type: string;
}

export interface BrowserLiveState {
  connected: boolean;
  server_name?: string | null;
  url?: string | null;
  title?: string | null;
  screenshot_base64?: string | null;
  screenshot_mime: string;
  snapshot_excerpt?: string | null;
  error?: string | null;
}

export async function apiUploadFile(
  projectId: string,
  file: File,
  conversationId?: string | null
): Promise<SandboxFileItem> {
  const form = new FormData();
  form.append("file", file);
  if (conversationId) {
    form.append("conversation_id", conversationId);
  }
  const res = await fetch(`${API_URL}/api/v1/projects/${projectId}/files/upload`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return (await res.json()) as SandboxFileItem;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  sequence?: number;
  reply_to_message_id?: string | null;
  sender_type: string;
  sender_id: string | null;
  message_type: string;
  content: string;
  metadata_json?: Record<string, unknown>;
  created_at: string;
  isStreaming?: boolean;
}

export interface ApprovalItem {
  id: string;
  run_id: string;
  agent_id: string;
  tool_name: string;
  action_name: string;
  risk_level: string;
  args_sha256: string;
  redacted_args_json: Record<string, unknown>;
  status: string;
  created_at: string;
}

export interface WorkflowGraphNode {
  id: string;
  type: "trigger" | "agent" | "condition" | "approval" | "output" | "note" | string;
  position: { x: number; y: number };
  data: Record<string, unknown>;
  style?: Record<string, unknown>;
  width?: number;
  height?: number;
}

export interface WorkflowGraphEdge {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  type?: string;
}

export interface WorkflowGraph {
  nodes: WorkflowGraphNode[];
  edges: WorkflowGraphEdge[];
}

export interface WorkflowNodeRunItem {
  id: string;
  workflow_run_id: string;
  node_id: string;
  node_type: string;
  status: string;
  agent_run_id: string | null;
  approval_id: string | null;
  input_text: string | null;
  output_text: string | null;
  metadata_json: Record<string, unknown>;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface WorkflowRunItem {
  id: string;
  workflow_id: string;
  project_id: string;
  status: string;
  trigger_mode: string;
  target_node_id: string | null;
  context_json: Record<string, unknown>;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
  node_runs: WorkflowNodeRunItem[];
}

export interface WorkflowItem {
  id: string;
  project_id: string;
  name: string;
  description: string;
  template_key: string | null;
  is_enabled: boolean;
  graph_json: WorkflowGraph;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: string | null;
  webhook_enabled?: boolean;
  has_webhook_token?: boolean;
  created_at: string;
  updated_at: string;
  latest_run: WorkflowRunItem | null;
}

export interface WorkflowTemplateItem {
  key: string;
  name: string;
  description: string;
  preview: {
    nodes: Array<{ x: number; y: number; w: number; h: number; tone: string }>;
    edges: number[][];
  };
  graph: WorkflowGraph;
}

export interface LibraryDocumentItem {
  id: string;
  project_id: string;
  title: string;
  source_type: string;
  file_path: string | null;
  mime_type: string;
  byte_size: number;
  sha256: string;
  chunk_count: number;
  status: string;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface LibrarySearchHit {
  chunk_id: string;
  document_id: string;
  title: string;
  source_type: string;
  file_path: string | null;
  chunk_index: number;
  content: string;
  score: number;
  lexical_score: number;
  vector_score: number;
}

export interface ChannelBridgeItem {
  id: string;
  platform: "telegram" | "discord";
  is_enabled: boolean;
  bot_token_credential_id: string | null;
  allowed_external_user_ids_json: string[];
  default_project_id: string | null;
  default_conversation_id: string | null;
  notify_approvals: boolean;
  last_status: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChannelBindingItem {
  id: string;
  bridge_id: string;
  platform: "telegram" | "discord";
  external_chat_id: string;
  external_label: string;
  project_id: string;
  conversation_id: string;
  created_at: string;
}

export interface DetectedCliItem {
  provider_type: string;
  label: string;
  binary: string;
  detected: boolean;
  default_base_url: string;
  default_model: string;
}

export interface OnboardingTeamPresetItem {
  id: string;
  name: string;
  description: string;
  slugs: string[];
}

export interface OnboardingStatus {
  needs_onboarding: boolean;
  projects_count: number;
  providers_count: number;
  agents_count: number;
  detected_clis: DetectedCliItem[];
  team_presets: OnboardingTeamPresetItem[];
}

export interface OnboardingBootstrapResult {
  project_id: string;
  project_name: string;
  provider_id: string | null;
  conversation_id: string;
  agent_ids: string[];
  agent_slugs: string[];
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...options,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : "Error de red";
    throw new Error(
      `No se pudo conectar con la API (${API_URL}): ${detail}. Verificá que el backend esté corriendo.`
    );
  }
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const CODER_VARIANTS = [
  "default",
  "low",
  "medium",
  "high",
  "xhigh",
  "thinking",
] as const;

export type CoderVariant = (typeof CODER_VARIANTS)[number];

export const CLI_PROVIDER_TYPES_SET: ReadonlySet<string> = new Set([
  "opencode_cli",
  "gemini_acp",
  "antigravity_acp",
  "claude_code_cli",
  "codex_cli",
]);

export type CodingTaskStatus =
  | "preparing"
  | "queued"
  | "running"
  | "ready_for_review"
  | "in_qa"
  | "branch_published"
  | "failed"
  | "discarded";

export type CodingTestStatus = "none" | "running" | "passed" | "failed";

export interface LocalRepoItem {
  name: string;
  rel_path: string;
  abs_path: string;
  current_branch: string;
  is_clean: boolean;
  default_base_branch: string;
  test_command: string | null;
  setup_command: string | null;
  copy_untracked_globs: string[];
  auto_bootstrap: boolean;
  detected_setup_command: string | null;
  detected_test_command: string | null;
}

export interface LocalReposResponse {
  host_projects_configured: boolean;
  repos: LocalRepoItem[];
}

export interface CoderRepoConfigUpsertRequestBody {
  repo_rel_path: string;
  default_base_branch?: string;
  test_command?: string | null;
  setup_command?: string | null;
  copy_untracked_globs?: string[];
  auto_bootstrap?: boolean;
}

export interface CoderRepoConfig {
  id: string;
  project_id: string;
  repo_rel_path: string;
  default_base_branch: string;
  test_command: string | null;
  setup_command: string | null;
  copy_untracked_globs: string[];
  auto_bootstrap: boolean;
  created_at: string;
  updated_at: string;
}

export interface CodingTaskStep {
  kind: string;
  tool_name: string;
  label: string;
  status: string;
  duration_ms: number | null;
  target: string;
}

export interface CodingTaskTurnItem {
  id: string;
  task_id: string;
  turn_index: number;
  agent_id: string | null;
  agent_slug: string | null;
  agent_name: string | null;
  agent_avatar_color: string | null;
  run_id: string | null;
  kind: string;
  prompt: string;
  model_id: string | null;
  reasoning_effort: string | null;
  status: string;
  summary_text: string | null;
  steps: CodingTaskStep[];
  created_at: string;
  updated_at: string;
}

export interface CodingTaskItem {
  id: string;
  project_id: string;
  title: string;
  initial_prompt: string;
  repo_name: string;
  repo_rel_path: string;
  base_branch: string;
  base_commit_sha: string | null;
  branch_name: string;
  sandbox_path: string;
  status: CodingTaskStatus;
  current_agent_id: string | null;
  current_agent_slug: string | null;
  current_agent_name: string | null;
  current_agent_avatar_color: string | null;
  active_run_id: string | null;
  provider_connection_id: string | null;
  model_id: string | null;
  reasoning_effort: string | null;
  test_command: string | null;
  last_test_status: CodingTestStatus;
  last_test_output: string | null;
  last_test_duration_ms: number | null;
  diff_stat: string | null;
  files_changed: string[];
  change_summary: string | null;
  published_branch_name: string | null;
  published_at: string | null;
  bootstrap_log: string | null;
  error_message: string | null;
  last_step_label: string | null;
  created_at: string;
  updated_at: string;
}

export interface CodingTaskDetail extends CodingTaskItem {
  turns: CodingTaskTurnItem[];
}

export interface CodingTaskCreateRequestBody {
  title: string;
  prompt: string;
  repo_rel_path: string;
  agent_id: string;
  provider_connection_id?: string | null;
  model_id?: string | null;
  reasoning_effort?: string | null;
  base_branch?: string | null;
  branch_name?: string | null;
  test_command?: string | null;
}

export interface CodingTaskDiff {
  branch_name: string;
  base_branch: string;
  diff_stat: string;
  files_changed: string[];
  diff_text: string;
  has_changes: boolean;
}

export interface CodingTaskRedirectRequestBody {
  instruction: string;
  model_id?: string | null;
  reasoning_effort?: string | null;
  provider_connection_id?: string | null;
}

export interface CodingTaskHandoffRequestBody {
  target_agent_id: string;
  instruction: string;
  model_id?: string | null;
  reasoning_effort?: string | null;
  provider_connection_id?: string | null;
}

export interface CodingTaskRunTestsRequestBody {
  command?: string | null;
  save_as_repo_default?: boolean;
}

export interface PublishBranchRequestBody {
  branch_name?: string | null;
  commit_message?: string | null;
}

export interface PublishBranchResponse {
  status: "published" | "collision";
  branch_name: string;
  suggested_branch_name: string | null;
  commit_sha: string | null;
  reason?: string | null;
  detail?: string;
}

export interface DiscardCodingTaskResponse {
  discarded: boolean;
}

export interface LocalBranchItem {
  name: string;
  is_current: boolean;
  is_ade_branch: boolean;
  last_commit_sha: string;
  last_commit_subject: string;
}

export interface LocalCommitItem {
  sha: string;
  subject: string;
  author: string;
  relative_date: string;
}

export interface LocalRepoGitOverview {
  repo_rel_path: string;
  current_branch: string;
  is_clean: boolean;
  status_entries: string[];
  branches: LocalBranchItem[];
  recent_commits: LocalCommitItem[];
}

export interface GitActionResult {
  ok: boolean;
  message: string;
  overview: LocalRepoGitOverview;
}

export interface CodingTestPreset {
  id: string;
  label: string;
  command: string;
  kind: "suite" | "file";
}

/**
 * Publishes the task sandbox branch to the local repository, preserving the 409
 * branch-collision payload (including `suggested_branch_name`) instead of
 * throwing as `apiFetch` does for non-2xx responses.
 */
export async function publishCodingTaskBranch(
  projectId: string,
  taskId: string,
  body: PublishBranchRequestBody = {}
): Promise<PublishBranchResponse> {
  let res: Response;
  try {
    res = await fetch(
      `${API_URL}/api/v1/projects/${projectId}/coder/tasks/${taskId}/publish-branch`,
      {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      }
    );
  } catch (err) {
    const detail = err instanceof Error ? err.message : "Error de red";
    throw new Error(
      `No se pudo conectar con la API (${API_URL}): ${detail}. Verificá que el backend esté corriendo.`
    );
  }
  if (!res.ok && res.status !== 409) {
    const text = await res.text();
    let detailMessage = text || `HTTP ${res.status}`;
    if (text) {
      try {
        const parsed = JSON.parse(text) as { detail?: unknown };
        if (typeof parsed?.detail === "string" && parsed.detail.trim()) {
          detailMessage = parsed.detail;
        }
      } catch {
        // Keep raw text if the error response is not JSON.
      }
    }
    throw new Error(detailMessage);
  }
  return (await res.json()) as PublishBranchResponse;
}
