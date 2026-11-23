export const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const APP_DISPLAY_NAME =
  process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

export interface Project {
  id: string;
  name: string;
  description: string;
  status: string;
}

export interface AgentProfile {
  id: string;
  project_id: string;
  slug: string;
  name: string;
  description: string;
  avatar_color: string;
  system_instructions: string;
  model_id: string;
  is_enabled: boolean;
  observable_status: string;
}

export interface Conversation {
  id: string;
  project_id: string;
  type: string;
  title: string;
  coordinator_agent_id: string | null;
  participant_agent_ids: string[];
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

export interface ChatMessage {
  id: string;
  conversation_id: string;
  sender_type: string;
  sender_id: string | null;
  message_type: string;
  content: string;
  created_at: string;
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
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}
