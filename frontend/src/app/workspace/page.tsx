"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  ActivityRunSummary,
  AgentProfile,
  API_URL,
  apiFetch,
  APP_DISPLAY_NAME,
  ApprovalItem,
  BoardNoteItem,
  ChatMessage,
  Conversation,
  PostMessageResult,
  Project,
  ProjectMetrics,
  ProviderItem,
  TaskItem,
} from "@/lib/api";

import { SettingsPanel } from "@/features/settings/SettingsPanel";
import { RoutinesPanel, VoiceCallPanel } from "@/features/voice/VoiceAndRoutinesPanels";

type WorkspaceTab = "chat" | "pending" | "board" | "activity" | "voice" | "routines" | "settings";

const STATUS_BADGE: Record<string, string> = {
  idle: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  thinking: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  working: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  awaiting_approval: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  waiting_for_input: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  in_call: "bg-purple-500/15 text-purple-300 border-purple-500/30",
  failed: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  disabled: "bg-slate-700/40 text-slate-400 border-slate-700",
};

const NOTE_KIND_BADGE: Record<string, string> = {
  finding: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  decision: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  blocker: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  progress: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
};

export default function WorkspacePage() {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("chat");
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [agents, setAgents] = useState<AgentProfile[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConv, setActiveConv] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [notes, setNotes] = useState<BoardNoteItem[]>([]);
  const [activity, setActivity] = useState<ActivityRunSummary[]>([]);
  const [metrics, setMetrics] = useState<ProjectMetrics | null>(null);

  const [draftMsg, setDraftMsg] = useState("");
  const [routingHint, setRoutingHint] = useState<string | null>(null);
  const [newProjectName, setNewProjectName] = useState("");
  const [newAgentSlug, setNewAgentSlug] = useState("");
  const [newAgentName, setNewAgentName] = useState("");
  const [newAgentProviderId, setNewAgentProviderId] = useState("");
  const [newAgentModelId, setNewAgentModelId] = useState("");
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [sendOpencodeSession, setSendOpencodeSession] = useState(true);

  const [showGroupForm, setShowGroupForm] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [groupAgentIds, setGroupAgentIds] = useState<string[]>([]);
  const [groupCoordinatorId, setGroupCoordinatorId] = useState("");

  const [taskResponses, setTaskResponses] = useState<Record<string, string>>({});
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [noteKind, setNoteKind] = useState<"finding" | "decision" | "blocker" | "progress">(
    "finding"
  );
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [noteFilter, setNoteFilter] = useState<string>("all");

  const [error, setError] = useState<string | null>(null);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));
  const humanInputTasks = tasks.filter(
    (t) => t.requires_human && t.status === "awaiting_input"
  );
  const pendingHumanCount = approvals.length + humanInputTasks.length;

  const loadProjects = useCallback(async () => {
    try {
      const list = await apiFetch<Project[]>("/api/v1/projects");
      setProjects(list);
      if (list.length > 0 && !activeProject) {
        setActiveProject(list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Iniciá sesión para acceder");
    }
  }, [activeProject]);

  const loadProjectData = useCallback(async (projectId: string) => {
    try {
      const [agentList, convList, apprList, taskList, noteList, actList, met, provList] =
        await Promise.all([
          apiFetch<AgentProfile[]>(`/api/v1/projects/${projectId}/agents`),
          apiFetch<Conversation[]>(`/api/v1/projects/${projectId}/conversations`),
          apiFetch<ApprovalItem[]>(`/api/v1/projects/${projectId}/approvals?status=pending`),
          apiFetch<TaskItem[]>(`/api/v1/projects/${projectId}/tasks`),
          apiFetch<BoardNoteItem[]>(`/api/v1/projects/${projectId}/board/notes`),
          apiFetch<ActivityRunSummary[]>(`/api/v1/projects/${projectId}/activity`),
          apiFetch<ProjectMetrics>(`/api/v1/projects/${projectId}/metrics`),
          apiFetch<ProviderItem[]>(`/api/v1/projects/${projectId}/providers`),
        ]);
      setAgents(agentList);
      setConversations(convList);
      setApprovals(apprList);
      setTasks(taskList);
      setNotes(noteList);
      setActivity(actList);
      setMetrics(met);
      setProviders(provList);
      if (convList.length > 0) {
        setActiveConv((prev) => prev ?? convList[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error al cargar el proyecto");
    }
  }, []);

  const loadMessages = useCallback(async (projectId: string, convId: string) => {
    try {
      const list = await apiFetch<ChatMessage[]>(
        `/api/v1/projects/${projectId}/conversations/${convId}/messages`
      );
      setMessages(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error al cargar mensajes");
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (!activeProject) return;
    void loadProjectData(activeProject.id);

    const es = new EventSource(
      `${API_URL}/api/v1/projects/${activeProject.id}/events/stream`,
      { withCredentials: true }
    );
    const refresh = () => {
      void loadProjectData(activeProject.id);
      if (activeConv) void loadMessages(activeProject.id, activeConv.id);
    };
    es.onmessage = refresh;
    es.addEventListener("run_completed", refresh);
    es.addEventListener("delegation_created", refresh);
    es.addEventListener("delegation_resolved", refresh);
    es.addEventListener("input_requested", refresh);
    es.addEventListener("approval_requested", () => void loadProjectData(activeProject.id));
    return () => es.close();
  }, [activeProject, activeConv, loadProjectData, loadMessages]);

  useEffect(() => {
    if (activeProject && activeConv) {
      setRoutingHint(null);
      void loadMessages(activeProject.id, activeConv.id);
    }
  }, [activeProject, activeConv, loadMessages]);

  async function handleCreateProject(e: FormEvent) {
    e.preventDefault();
    if (!newProjectName.trim()) return;
    setError(null);
    try {
      const created = await apiFetch<Project>("/api/v1/projects", {
        method: "POST",
        body: JSON.stringify({ name: newProjectName.trim() }),
      });
      setNewProjectName("");
      setProjects((prev) => [created, ...prev]);
      setActiveProject(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el proyecto");
    }
  }

  async function handleCreateAgent(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !newAgentSlug.trim() || !newAgentName.trim()) return;
    setError(null);
    try {
      const created = await apiFetch<AgentProfile>(
        `/api/v1/projects/${activeProject.id}/agents`,
        {
          method: "POST",
          body: JSON.stringify({
            slug: newAgentSlug.trim().toLowerCase(),
            name: newAgentName.trim(),
            provider_connection_id: newAgentProviderId || null,
            model_id: newAgentModelId.trim() || "mock-default",
            config_json: { send_opencode_session: sendOpencodeSession },
          }),
        }
      );
      setNewAgentSlug("");
      setNewAgentName("");
      setAgents((prev) => [...prev, created]);

      const conv = await apiFetch<Conversation>(
        `/api/v1/projects/${activeProject.id}/conversations`,
        {
          method: "POST",
          body: JSON.stringify({
            type: "direct",
            title: `Chat con ${created.name}`,
            agent_ids: [created.id],
          }),
        }
      );
      setConversations((prev) => [conv, ...prev]);
      setActiveConv(conv);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el agente");
    }
  }

  function toggleGroupAgent(agentId: string) {
    setGroupAgentIds((prev) =>
      prev.includes(agentId) ? prev.filter((id) => id !== agentId) : [...prev, agentId]
    );
  }

  async function handleCreateGroupConversation(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !groupTitle.trim() || groupAgentIds.length < 2) return;
    setError(null);
    try {
      const conv = await apiFetch<Conversation>(
        `/api/v1/projects/${activeProject.id}/conversations`,
        {
          method: "POST",
          body: JSON.stringify({
            type: "group",
            title: groupTitle.trim(),
            agent_ids: groupAgentIds,
            coordinator_agent_id: groupCoordinatorId || null,
          }),
        }
      );
      setGroupTitle("");
      setGroupAgentIds([]);
      setGroupCoordinatorId("");
      setShowGroupForm(false);
      setConversations((prev) => [conv, ...prev]);
      setActiveConv(conv);
      setActiveTab("chat");
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear la sala grupal");
    }
  }

  async function handleSendMessage(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !activeConv || !draftMsg.trim()) return;
    setError(null);
    const content = draftMsg.trim();
    setDraftMsg("");
    try {
      const res = await apiFetch<PostMessageResult>(
        `/api/v1/projects/${activeProject.id}/conversations/${activeConv.id}/messages`,
        {
          method: "POST",
          headers: { "Idempotency-Key": crypto.randomUUID() },
          body: JSON.stringify({ content }),
        }
      );
      if (res.enqueued_run_ids.length === 0 && res.routing_reason === "no_mention_or_coordinator") {
        setRoutingHint(
          "Ningún agente intervino: mencioná con @slug o definí un coordinador en la sala."
        );
      } else {
        setRoutingHint(null);
      }
      await loadMessages(activeProject.id, activeConv.id);
      await loadProjectData(activeProject.id);
    } catch (err) {
      setDraftMsg(content);
      setError(err instanceof Error ? err.message : "No se pudo enviar el mensaje");
    }
  }

  async function handleDecision(appr: ApprovalItem, decision: "approved" | "rejected") {
    if (!activeProject) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/approvals/${appr.id}/decide`, {
        method: "POST",
        body: JSON.stringify({
          decision,
          expected_args_sha256: appr.args_sha256,
        }),
      });
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo registrar la decisión");
    }
  }

  async function handleRespondTask(taskId: string) {
    if (!activeProject) return;
    const text = (taskResponses[taskId] || "").trim();
    if (!text) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/tasks/${taskId}/respond`, {
        method: "POST",
        body: JSON.stringify({ response_text: text }),
      });
      setTaskResponses((prev) => ({ ...prev, [taskId]: "" }));
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo enviar la respuesta");
    }
  }

  async function handleCreateTask(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !newTaskTitle.trim()) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/tasks`, {
        method: "POST",
        body: JSON.stringify({ title: newTaskTitle.trim() }),
      });
      setNewTaskTitle("");
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear la tarea");
    }
  }

  async function handleCreateNote(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !noteTitle.trim() || !noteContent.trim()) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/board/notes`, {
        method: "POST",
        body: JSON.stringify({
          kind: noteKind,
          title: noteTitle.trim(),
          content: noteContent.trim(),
        }),
      });
      setNoteTitle("");
      setNoteContent("");
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo guardar la nota");
    }
  }

  const activeParticipants = (activeConv?.participant_agent_ids || [])
    .map((id) => agentsById[id])
    .filter(Boolean);

  const visibleNotes =
    noteFilter === "all" ? notes : notes.filter((n) => n.kind === noteFilter);

  return (
    <div className="min-h-screen grid grid-cols-12 bg-slate-950 text-slate-100">
      {/* Sidebar Izquierda */}
      <aside className="col-span-3 border-r border-slate-800 p-4 flex flex-col gap-5 overflow-y-auto">
        <div className="flex items-center justify-between">
          <span className="font-semibold text-sm tracking-tight">{APP_DISPLAY_NAME}</span>
          <Link href="/login" className="text-xs text-sky-400 hover:underline">
            Auth
          </Link>
        </div>

        {error && (
          <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-2.5 text-xs text-rose-300">
            {error}
          </div>
        )}

        <section className="space-y-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Proyectos
          </h2>
          <form onSubmit={handleCreateProject} className="flex gap-1.5">
            <input
              value={newProjectName}
              onChange={(e) => setNewProjectName(e.target.value)}
              placeholder="Nuevo proyecto..."
              className="flex-1 rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs focus:border-sky-500 focus:outline-none"
            />
            <button
              type="submit"
              className="rounded-md bg-sky-500 px-2.5 py-1.5 text-xs font-medium text-slate-950"
            >
              +
            </button>
          </form>
          <ul className="space-y-1">
            {projects.map((p) => (
              <li key={p.id}>
                <button
                  onClick={() => {
                    setActiveProject(p);
                    setActiveConv(null);
                  }}
                  className={`w-full text-left rounded-md px-2.5 py-1.5 text-xs transition ${
                    activeProject?.id === p.id
                      ? "bg-slate-800 text-sky-300 font-medium"
                      : "text-slate-300 hover:bg-slate-900"
                  }`}
                >
                  {p.name}
                </button>
              </li>
            ))}
          </ul>
        </section>

        {activeProject && (
          <section className="space-y-2">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Conversaciones ({conversations.length})
              </h2>
              {agents.length >= 2 && (
                <button
                  type="button"
                  onClick={() => setShowGroupForm((v) => !v)}
                  className="text-[11px] text-sky-400 hover:underline"
                >
                  {showGroupForm ? "Cerrar" : "+ Sala grupal"}
                </button>
              )}
            </div>

            {showGroupForm && (
              <form
                onSubmit={handleCreateGroupConversation}
                className="rounded-lg border border-slate-800 bg-slate-900/80 p-2.5 space-y-2"
              >
                <input
                  value={groupTitle}
                  onChange={(e) => setGroupTitle(e.target.value)}
                  placeholder="Nombre de la sala grupal..."
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs"
                />
                <div className="space-y-1">
                  <p className="text-[11px] text-slate-400">Participantes (mín. 2):</p>
                  {agents.map((a) => (
                    <label key={a.id} className="flex items-center gap-1.5 text-xs">
                      <input
                        type="checkbox"
                        checked={groupAgentIds.includes(a.id)}
                        onChange={() => toggleGroupAgent(a.id)}
                      />
                      <span>
                        {a.name} (@{a.slug})
                      </span>
                    </label>
                  ))}
                </div>
                <select
                  value={groupCoordinatorId}
                  onChange={(e) => setGroupCoordinatorId(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs"
                >
                  <option value="">Sin coordinador (solo @menciones)</option>
                  {groupAgentIds.map((id) => {
                    const a = agentsById[id];
                    return a ? (
                      <option key={id} value={id}>
                        Coordinador: @{a.slug}
                      </option>
                    ) : null;
                  })}
                </select>
                <button
                  type="submit"
                  disabled={groupAgentIds.length < 2 || !groupTitle.trim()}
                  className="w-full rounded bg-sky-500 py-1 text-xs font-medium text-slate-950 disabled:opacity-40"
                >
                  Crear sala grupal
                </button>
              </form>
            )}

            <ul className="space-y-1">
              {conversations.map((c) => (
                <li key={c.id}>
                  <button
                    onClick={() => {
                      setActiveConv(c);
                      setActiveTab("chat");
                    }}
                    className={`w-full text-left rounded-md px-2.5 py-1.5 text-xs flex items-center justify-between transition ${
                      activeConv?.id === c.id && activeTab === "chat"
                        ? "bg-slate-800 text-sky-300 font-medium"
                        : "text-slate-300 hover:bg-slate-900"
                    }`}
                  >
                    <span className="truncate">{c.title}</span>
                    <span className="ml-2 rounded bg-slate-950 px-1.5 py-0.5 text-[10px] text-slate-400">
                      {c.type === "group" ? "Grupal" : "1:1"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {activeProject && (
          <section className="space-y-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Agentes ({agents.length})
            </h2>
            <form onSubmit={handleCreateAgent} className="space-y-1.5">
              <input
                value={newAgentSlug}
                onChange={(e) => setNewAgentSlug(e.target.value)}
                placeholder="slug (ej: investigador)"
                className="w-full rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs focus:border-sky-500 focus:outline-none"
              />
              <div className="flex gap-1.5">
                <input
                  value={newAgentName}
                  onChange={(e) => setNewAgentName(e.target.value)}
                  placeholder="Nombre visible"
                  className="flex-1 rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-xs focus:border-sky-500 focus:outline-none"
                />
                <button
                  type="submit"
                  className="rounded-md bg-slate-800 px-2.5 py-1.5 text-xs hover:bg-slate-700"
                >
                  Crear
                </button>
              </div>
              {providers.length > 0 && (
                <div className="space-y-1.5">
                  <select
                    value={newAgentProviderId}
                    onChange={(e) => setNewAgentProviderId(e.target.value)}
                    className="w-full rounded-md border border-slate-800 bg-slate-900 px-2 py-1 text-xs"
                  >
                    <option value="">Proveedor: Mock local</option>
                    {providers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.provider_type})
                      </option>
                    ))}
                  </select>
                  <input
                    value={newAgentModelId}
                    onChange={(e) => setNewAgentModelId(e.target.value)}
                    placeholder="model_id (ej: gpt-4o-mini)"
                    className="w-full rounded-md border border-slate-800 bg-slate-900 px-2.5 py-1 text-xs"
                  />
                </div>
              )}
              <label className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <input
                  type="checkbox"
                  checked={sendOpencodeSession}
                  onChange={(e) => setSendOpencodeSession(e.target.checked)}
                />
                <span>Enviar header x-opencode-session</span>
              </label>
            </form>
            <ul className="space-y-1.5">
              {agents.map((a) => (
                <li
                  key={a.id}
                  className="rounded-lg border border-slate-800 bg-slate-900/60 p-2 flex items-center justify-between"
                >
                  <div>
                    <p className="text-xs font-medium text-slate-200">{a.name}</p>
                    <p className="text-[11px] text-slate-400">@{a.slug}</p>
                  </div>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                      STATUS_BADGE[a.observable_status] || STATUS_BADGE.idle
                    }`}
                  >
                    {a.observable_status}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </aside>

      {/* Área Principal con Pestañas Operativas */}
      <main className="col-span-9 flex flex-col">
        <header className="border-b border-slate-800 px-5 py-3 flex items-center justify-between">
          <nav className="flex items-center gap-2">
            {(
              [
                { id: "chat", label: "Chat" },
                { id: "pending", label: `Pending & Tasks (${pendingHumanCount})` },
                { id: "board", label: `Board (${notes.length})` },
                { id: "activity", label: `Activity & Metrics (${activity.length})` },
                { id: "voice", label: "Voice" },
                { id: "routines", label: "Routines" },
                { id: "settings", label: "Settings" },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  activeTab === tab.id
                    ? "bg-sky-500 text-slate-950"
                    : "text-slate-300 hover:bg-slate-900"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </nav>
          {activeProject && (
            <span className="text-xs text-slate-400">Proyecto: {activeProject.name}</span>
          )}
        </header>

        {/* TAB 1: CHAT */}
        {activeTab === "chat" && (
          <div className="flex-1 flex flex-col min-h-0">
            <div className="border-b border-slate-800/70 px-5 py-2 text-xs text-slate-400">
              {activeConv
                ? activeConv.type === "group"
                  ? `${activeConv.title} · Sala grupal (${activeParticipants
                      .map((a) => `@${a.slug}`)
                      .join(", ")})`
                  : `${activeConv.title} · Chat directo 1:1`
                : "Seleccioná o creá una conversación"}
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-3">
              {messages.map((m) => {
                const senderAgent = m.sender_id ? agentsById[m.sender_id] : null;
                return (
                  <div
                    key={m.id}
                    className={`max-w-[80%] rounded-xl px-4 py-2.5 text-sm ${
                      m.sender_type === "user"
                        ? "ml-auto bg-sky-500/20 border border-sky-500/30 text-slate-100"
                        : m.message_type === "progress_ack"
                        ? "bg-slate-900/60 border border-slate-800 text-slate-400 italic"
                        : "bg-slate-900 border border-slate-800 text-slate-200"
                    }`}
                  >
                    {senderAgent && (
                      <p className="mb-1 text-[11px] font-semibold text-sky-400">
                        {senderAgent.name} (@{senderAgent.slug})
                      </p>
                    )}
                    <p className="whitespace-pre-wrap">{m.content}</p>
                  </div>
                );
              })}
            </div>
            <div className="border-t border-slate-800 p-4 space-y-2">
              {activeConv?.type === "group" && activeParticipants.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-slate-400">Mencionar:</span>
                  {activeParticipants.map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      onClick={() =>
                        setDraftMsg((prev) => `${prev}${prev ? " " : ""}@${a.slug} `)
                      }
                      className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-sky-300 hover:border-sky-500"
                    >
                      @{a.slug}
                    </button>
                  ))}
                </div>
              )}
              {routingHint && (
                <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-300">
                  {routingHint}
                </p>
              )}
              <form onSubmit={handleSendMessage} className="flex gap-2">
                <input
                  value={draftMsg}
                  onChange={(e) => setDraftMsg(e.target.value)}
                  placeholder={
                    activeConv?.type === "group"
                      ? "Escribí usando @slug para dirigir el turno..."
                      : "Escribí una instrucción para el agente..."
                  }
                  disabled={!activeConv}
                  className="flex-1 rounded-lg border border-slate-800 bg-slate-900 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none disabled:opacity-50"
                />
                <button
                  type="submit"
                  disabled={!activeConv}
                  className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-sky-400 disabled:opacity-50"
                >
                  Enviar
                </button>
              </form>
            </div>
          </div>
        )}

        {/* TAB 2: PENDING & TASKS */}
        {activeTab === "pending" && (
          <div className="flex-1 overflow-y-auto p-6 grid grid-cols-2 gap-6">
            <section className="space-y-4">
              <h2 className="text-sm font-semibold text-amber-300">
                Requieren Intervención Humana ({pendingHumanCount})
              </h2>

              {approvals.map((appr) => (
                <div
                  key={appr.id}
                  className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 space-y-2.5"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-amber-300">
                      Aprobación: {appr.tool_name}.{appr.action_name}
                    </span>
                    <span className="text-[10px] uppercase text-amber-400">
                      {appr.risk_level}
                    </span>
                  </div>
                  <pre className="rounded bg-slate-950 p-2 text-[11px] text-slate-300 overflow-x-auto">
                    {JSON.stringify(appr.redacted_args_json, null, 2)}
                  </pre>
                  <div className="flex gap-2">
                    <button
                      onClick={() => void handleDecision(appr, "approved")}
                      className="flex-1 rounded-md bg-emerald-500 py-1.5 text-xs font-medium text-slate-950 hover:bg-emerald-400"
                    >
                      Aprobar
                    </button>
                    <button
                      onClick={() => void handleDecision(appr, "rejected")}
                      className="flex-1 rounded-md border border-rose-500/40 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/10"
                    >
                      Rechazar
                    </button>
                  </div>
                </div>
              ))}

              {humanInputTasks.map((t) => (
                <div
                  key={t.id}
                  className="rounded-xl border border-sky-500/30 bg-sky-500/5 p-4 space-y-2.5"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-sky-300">
                      Input requerido: {t.title}
                    </span>
                    <span className="text-[10px] uppercase text-sky-400">{t.priority}</span>
                  </div>
                  <p className="text-xs text-slate-300">{t.question_prompt || t.description}</p>
                  <div className="flex gap-2">
                    <input
                      value={taskResponses[t.id] || ""}
                      onChange={(e) =>
                        setTaskResponses((prev) => ({ ...prev, [t.id]: e.target.value }))
                      }
                      placeholder="Escribí tu respuesta para reanudar al agente..."
                      className="flex-1 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
                    />
                    <button
                      onClick={() => void handleRespondTask(t.id)}
                      className="rounded-md bg-sky-500 px-3 py-1.5 text-xs font-medium text-slate-950"
                    >
                      Responder
                    </button>
                  </div>
                </div>
              ))}

              {pendingHumanCount === 0 && (
                <p className="text-xs text-slate-500">
                  No hay aprobaciones ni solicitudes de información pendientes.
                </p>
              )}
            </section>

            <section className="space-y-4">
              <h2 className="text-sm font-semibold text-slate-200">
                Tareas del Proyecto ({tasks.length})
              </h2>
              <form onSubmit={handleCreateTask} className="flex gap-2">
                <input
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                  placeholder="Nueva tarea operativa..."
                  className="flex-1 rounded-md border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs"
                />
                <button
                  type="submit"
                  className="rounded-md bg-slate-800 px-3 py-1.5 text-xs hover:bg-slate-700"
                >
                  Agregar
                </button>
              </form>
              <ul className="space-y-2">
                {tasks.map((t) => (
                  <li
                    key={t.id}
                    className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-slate-200">{t.title}</span>
                      <span className="text-[10px] uppercase text-slate-400">{t.status}</span>
                    </div>
                    {t.human_response && (
                      <p className="text-[11px] text-emerald-300">
                        Respuesta: {t.human_response}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          </div>
        )}

        {/* TAB 3: BOARD */}
        {activeTab === "board" && (
          <div className="flex-1 overflow-y-auto p-6 space-y-6">
            <form
              onSubmit={handleCreateNote}
              className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3"
            >
              <div className="flex gap-2">
                <select
                  value={noteKind}
                  onChange={(e) =>
                    setNoteKind(
                      e.target.value as "finding" | "decision" | "blocker" | "progress"
                    )
                  }
                  className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
                >
                  <option value="finding">Finding</option>
                  <option value="decision">Decision</option>
                  <option value="blocker">Blocker</option>
                  <option value="progress">Progress</option>
                </select>
                <input
                  value={noteTitle}
                  onChange={(e) => setNoteTitle(e.target.value)}
                  placeholder="Título de la nota (pasiva, no ejecutable)..."
                  className="flex-1 rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs"
                />
              </div>
              <textarea
                value={noteContent}
                onChange={(e) => setNoteContent(e.target.value)}
                rows={3}
                placeholder="Hallazgo, decisión o bloqueo..."
                className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs"
              />
              <button
                type="submit"
                className="rounded-md bg-sky-500 px-4 py-1.5 text-xs font-medium text-slate-950"
              >
                Publicar nota
              </button>
            </form>

            <div className="flex items-center gap-2">
              {["all", "finding", "decision", "blocker", "progress"].map((k) => (
                <button
                  key={k}
                  onClick={() => setNoteFilter(k)}
                  className={`rounded-full px-3 py-1 text-xs capitalize ${
                    noteFilter === k
                      ? "bg-slate-800 text-sky-300"
                      : "text-slate-400 hover:bg-slate-900"
                  }`}
                >
                  {k}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-2 gap-4">
              {visibleNotes.map((n) => (
                <article
                  key={n.id}
                  className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-slate-100">{n.title}</h3>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] uppercase ${
                        NOTE_KIND_BADGE[n.kind] || NOTE_KIND_BADGE.progress
                      }`}
                    >
                      {n.kind}
                    </span>
                  </div>
                  <p className="text-xs text-slate-300 whitespace-pre-wrap">{n.content}</p>
                </article>
              ))}
            </div>
          </div>
        )}

        {/* TAB 4: ACTIVITY & METRICS */}
        {activeTab === "activity" && (
          <div className="flex-1 overflow-y-auto p-6 space-y-6">
            {metrics && (
              <div className="grid grid-cols-4 gap-3">
                {[
                  { label: "Total Corridas", value: metrics.total_runs },
                  { label: "Completadas", value: metrics.completed_runs },
                  { label: "Fallidas", value: metrics.failed_runs },
                  { label: "Delegadas", value: metrics.delegated_runs },
                  { label: "Tools OK", value: metrics.succeeded_tool_calls },
                  { label: "Bloqueadas (Permisos)", value: metrics.permission_denied_tool_calls },
                  {
                    label: "Tokens (In / Out)",
                    value: `${metrics.total_input_tokens} / ${metrics.total_output_tokens}`,
                  },
                  {
                    label: "Duración Promedio",
                    value: metrics.avg_duration_ms ? `${metrics.avg_duration_ms} ms` : "—",
                  },
                ].map((card) => (
                  <div
                    key={card.label}
                    className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5"
                  >
                    <p className="text-[11px] text-slate-400">{card.label}</p>
                    <p className="mt-1 text-lg font-semibold text-slate-100">{card.value}</p>
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-3">
              <h2 className="text-sm font-semibold text-slate-200">
                Traza de Ejecuciones y Tool Calls
              </h2>
              {activity.map((r) => {
                const ag = agentsById[r.agent_id];
                return (
                  <div
                    key={r.id}
                    className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-sky-300">
                          @{ag?.slug || r.agent_id.slice(0, 6)}
                        </span>
                        <span className="text-slate-400">{r.trigger_type}</span>
                        {r.parent_run_id && (
                          <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] text-indigo-300">
                            Delegada · depth {r.depth}
                          </span>
                        )}
                      </div>
                      <span className="uppercase font-medium text-slate-200">{r.status}</span>
                    </div>
                    {r.error_message && (
                      <p className="text-rose-300">Error: {r.error_message}</p>
                    )}
                    {r.tool_executions.length > 0 && (
                      <ul className="space-y-1 border-t border-slate-800 pt-2">
                        {r.tool_executions.map((te) => (
                          <li key={te.id} className="flex items-center justify-between text-[11px]">
                            <span className="text-slate-300">
                              {te.tool} ({te.risk_level})
                            </span>
                            <span className="text-slate-400">
                              {te.status}
                              {te.duration_ms !== null ? ` · ${te.duration_ms}ms` : ""}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* TAB 5: VOICE */}
        {activeTab === "voice" && activeProject && (
          <VoiceCallPanel
            projectId={activeProject.id}
            conversations={conversations}
            agents={agents}
            onRefresh={() => loadProjectData(activeProject.id)}
            onError={setError}
          />
        )}

        {/* TAB 6: ROUTINES */}
        {activeTab === "routines" && activeProject && (
          <RoutinesPanel
            projectId={activeProject.id}
            agents={agents}
            onRefresh={() => loadProjectData(activeProject.id)}
            onError={setError}
          />
        )}

        {/* TAB 7: SETTINGS & INTEGRATIONS */}
        {activeTab === "settings" && activeProject && (
          <SettingsPanel
            projectId={activeProject.id}
            agents={agents}
            onRefreshAgents={() => loadProjectData(activeProject.id)}
            onError={setError}
          />
        )}
      </main>
    </div>
  );
}
