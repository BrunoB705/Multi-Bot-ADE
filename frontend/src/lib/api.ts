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
  system_instructions: string;
  provider_connection_id: string | null;
  model_id: string;
  talker_model_id: string | null;
  daily_token_budget: number | null;
  max_steps: number;
  is_enabled: boolean;
  observable_status: string;
  config_json?: Record<string, unknown>;
}

export interface AgentPresetItem {
  slug: string;
  name: string;
  description: string;
  system_instructions: string;
  recommended_tools: string[];
  skill_filename: string;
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
  project_id: string;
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
  url: string;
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
  interval_minutes: number;
  is_enabled: boolean;
  consecutive_failures: number;
  max_consecutive_failures: number;
  execution_count?: number;
  next_run_at: string;
  last_status: string | null;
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
