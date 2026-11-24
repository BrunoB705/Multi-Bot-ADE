export interface MobileProject {
  id: string;
  name: string;
}

export interface MobileAgent {
  id: string;
  slug: string;
  name: string;
  observable_status: string;
}

export interface MobileApproval {
  id: string;
  tool_name: string;
  action_name: string;
  risk_level: string;
  args_sha256: string;
  redacted_args_json: Record<string, unknown>;
}

export interface MobileTask {
  id: string;
  title: string;
  question_prompt: string | null;
  status: string;
  requires_human: boolean;
}

export class AdeMobileClient {
  constructor(private readonly baseUrl: string) {}

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const res = await fetch(`${this.baseUrl.replace(/\/$/, "")}${path}`, {
      ...init,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...(init.headers || {}),
      },
    });
    if (!res.ok) {
      throw new Error((await res.text()) || `HTTP ${res.status}`);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }

  login(email: string, password: string) {
    return this.request("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
  }

  listProjects() {
    return this.request<MobileProject[]>("/api/v1/projects");
  }

  listAgents(projectId: string) {
    return this.request<MobileAgent[]>(`/api/v1/projects/${projectId}/agents`);
  }

  listPendingApprovals(projectId: string) {
    return this.request<MobileApproval[]>(
      `/api/v1/projects/${projectId}/approvals?status=pending`
    );
  }

  decideApproval(
    projectId: string,
    approval: MobileApproval,
    decision: "approved" | "rejected"
  ) {
    return this.request(`/api/v1/projects/${projectId}/approvals/${approval.id}/decide`, {
      method: "POST",
      body: JSON.stringify({
        decision,
        expected_args_sha256: approval.args_sha256,
      }),
    });
  }

  listPendingInputs(projectId: string) {
    return this.request<MobileTask[]>(
      `/api/v1/projects/${projectId}/tasks?requires_human=true&status=awaiting_input`
    );
  }

  respondTask(projectId: string, taskId: string, responseText: string) {
    return this.request(`/api/v1/projects/${projectId}/tasks/${taskId}/respond`, {
      method: "POST",
      body: JSON.stringify({ response_text: responseText }),
    });
  }
}
