"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  AgentProfile,
  AgentRunItem,
  API_URL,
  apiFetch,
  APP_DISPLAY_NAME,
  ApprovalItem,
  ChatMessage,
  Conversation,
  PostMessageResult,
  Project,
} from "@/lib/api";

const STATUS_BADGE: Record<string, string> = {
  idle: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  thinking: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  working: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  awaiting_approval: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  waiting_for_input: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  failed: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  disabled: "bg-slate-700/40 text-slate-400 border-slate-700",
};

export default function WorkspacePage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [agents, setAgents] = useState<AgentProfile[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConv, setActiveConv] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [runs, setRuns] = useState<AgentRunItem[]>([]);
  const [draftMsg, setDraftMsg] = useState("");
  const [routingHint, setRoutingHint] = useState<string | null>(null);

  const [newProjectName, setNewProjectName] = useState("");
  const [newAgentSlug, setNewAgentSlug] = useState("");
  const [newAgentName, setNewAgentName] = useState("");

  const [showGroupForm, setShowGroupForm] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [groupAgentIds, setGroupAgentIds] = useState<string[]>([]);
  const [groupCoordinatorId, setGroupCoordinatorId] = useState("");

  const [error, setError] = useState<string | null>(null);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));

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
    const [agentList, convList, apprList, runList] = await Promise.all([
      apiFetch<AgentProfile[]>(`/api/v1/projects/${projectId}/agents`),
      apiFetch<Conversation[]>(`/api/v1/projects/${projectId}/conversations`),
      apiFetch<ApprovalItem[]>(`/api/v1/projects/${projectId}/approvals?status=pending`),
      apiFetch<AgentRunItem[]>(`/api/v1/projects/${projectId}/runs`),
    ]);
    setAgents(agentList);
    setConversations(convList);
    setApprovals(apprList);
    setRuns(runList.slice(0, 12));
    if (convList.length > 0) {
      setActiveConv((prev) => prev ?? convList[0]);
    }
  }, []);

  const loadMessages = useCallback(async (projectId: string, convId: string) => {
    const list = await apiFetch<ChatMessage[]>(
      `/api/v1/projects/${projectId}/conversations/${convId}/messages`
    );
    setMessages(list);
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
    const created = await apiFetch<Project>("/api/v1/projects", {
      method: "POST",
      body: JSON.stringify({ name: newProjectName.trim() }),
    });
    setNewProjectName("");
    setProjects((prev) => [created, ...prev]);
    setActiveProject(created);
  }

  async function handleCreateAgent(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !newAgentSlug.trim() || !newAgentName.trim()) return;
    const created = await apiFetch<AgentProfile>(
      `/api/v1/projects/${activeProject.id}/agents`,
      {
        method: "POST",
        body: JSON.stringify({
          slug: newAgentSlug.trim().toLowerCase(),
          name: newAgentName.trim(),
          model_id: "mock-default",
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
  }

  function toggleGroupAgent(agentId: string) {
    setGroupAgentIds((prev) =>
      prev.includes(agentId) ? prev.filter((id) => id !== agentId) : [...prev, agentId]
    );
  }

  async function handleCreateGroupConversation(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !groupTitle.trim() || groupAgentIds.length < 2) return;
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
  }

  async function handleSendMessage(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !activeConv || !draftMsg.trim()) return;
    const content = draftMsg.trim();
    setDraftMsg("");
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
  }

  async function handleDecision(appr: ApprovalItem, decision: "approved" | "rejected") {
    if (!activeProject) return;
    await apiFetch(`/api/v1/projects/${activeProject.id}/approvals/${appr.id}/decide`, {
      method: "POST",
      body: JSON.stringify({
        decision,
        expected_args_sha256: appr.args_sha256,
      }),
    });
    await loadProjectData(activeProject.id);
  }

  const activeParticipants = (activeConv?.participant_agent_ids || [])
    .map((id) => agentsById[id])
    .filter(Boolean);

  return (
    <div className="min-h-screen grid grid-cols-12 bg-slate-950 text-slate-100">
      {/* Sidebar Izquierda: Proyectos, Conversaciones y Agentes */}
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
                    onClick={() => setActiveConv(c)}
                    className={`w-full text-left rounded-md px-2.5 py-1.5 text-xs flex items-center justify-between transition ${
                      activeConv?.id === c.id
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

      {/* Panel Central: Chat 1:1 y Grupal */}
      <main className="col-span-6 flex flex-col border-r border-slate-800">
        <header className="border-b border-slate-800 px-5 py-3 flex items-center justify-between">
          <div>
            <h1 className="text-sm font-semibold">
              {activeConv ? activeConv.title : "Seleccioná o creá una conversación"}
            </h1>
            <p className="text-xs text-slate-400">
              {activeConv?.type === "group"
                ? `Sala grupal · Participantes: ${activeParticipants
                    .map((a) => `@${a.slug}`)
                    .join(", ")}`
                : "Conversación directa 1:1"}
            </p>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto p-5 space-y-3">
          {messages.map((m) => {
            const senderAgent = m.sender_id ? agentsById[m.sender_id] : null;
            return (
              <div
                key={m.id}
                className={`max-w-[85%] rounded-xl px-4 py-2.5 text-sm ${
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
                  onClick={() => setDraftMsg((prev) => `${prev}${prev ? " " : ""}@${a.slug} `)}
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
      </main>

      {/* Panel Derecho: Aprobaciones + Corridas y Delegaciones */}
      <aside className="col-span-3 p-4 space-y-6 overflow-y-auto">
        <section className="space-y-3">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Aprobaciones Pendientes ({approvals.length})
          </h2>
          {approvals.length === 0 ? (
            <p className="text-xs text-slate-500">
              No hay operaciones sensibles esperando autorización.
            </p>
          ) : (
            <div className="space-y-3">
              {approvals.map((appr) => (
                <div
                  key={appr.id}
                  className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-amber-300">
                      {appr.tool_name}.{appr.action_name}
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
            </div>
          )}
        </section>

        <section className="space-y-2.5">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Actividad y Delegaciones ({runs.length})
          </h2>
          {runs.length === 0 ? (
            <p className="text-xs text-slate-500">Todavía no hay ejecuciones registradas.</p>
          ) : (
            <ul className="space-y-2">
              {runs.map((r) => {
                const ag = agentsById[r.agent_id];
                return (
                  <li
                    key={r.id}
                    className="rounded-lg border border-slate-800 bg-slate-900/60 p-2.5 text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-slate-200">
                        @{ag?.slug || r.agent_id.slice(0, 6)}
                      </span>
                      <span className="text-[10px] uppercase text-sky-300">{r.status}</span>
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-400">
                      <span>{r.trigger_type}</span>
                      {r.parent_run_id && (
                        <span className="text-indigo-300">Sub-run (depth {r.depth})</span>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </aside>
    </div>
  );
}
