"use client";

import { MessageSquare, Users, X } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { AgentProfile, apiFetch, Conversation } from "@/lib/api";

interface CreateConversationModalProps {
  open: boolean;
  initialMode?: "group" | "direct";
  projectId: string | null;
  agents: AgentProfile[];
  conversations: Conversation[];
  onClose: () => void;
  onCreated: (conv: Conversation) => void;
  onError: (msg: string | null) => void;
}

const inputBase =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export function CreateConversationModal({
  open,
  initialMode = "group",
  projectId,
  agents,
  conversations,
  onClose,
  onCreated,
  onError,
}: CreateConversationModalProps) {
  const [mode, setMode] = useState<"group" | "direct">(initialMode);
  const [groupTitle, setGroupTitle] = useState("");
  const [groupInstructions, setGroupInstructions] = useState("");
  const [groupChatMode, setGroupChatMode] = useState<"natural" | "guided_debate">("natural");
  const [groupAgentIds, setGroupAgentIds] = useState<string[]>([]);
  const [groupCoordinatorId, setGroupCoordinatorId] = useState("");
  const [groupAllowAgentToAgent, setGroupAllowAgentToAgent] = useState(true);
  const [groupMaxAgentHops, setGroupMaxAgentHops] = useState(6);
  const [groupSourceConvId, setGroupSourceConvId] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const canCreateGroup = agents.length >= 2;
  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));

  useEffect(() => {
    if (!open) return;
    setMode(initialMode === "group" && agents.length >= 2 ? "group" : agents.length >= 2 ? initialMode : "direct");
  }, [open, initialMode, agents.length]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open || !projectId) return null;

  function toggleGroupAgent(agentId: string) {
    setGroupAgentIds((prev) =>
      prev.includes(agentId) ? prev.filter((id) => id !== agentId) : [...prev, agentId]
    );
  }

  async function handleCreateDirect(agent: AgentProfile) {
    if (!projectId) return;
    onError(null);
    setSubmitting(true);
    try {
      const conv = await apiFetch<Conversation>(
        `/api/v1/projects/${projectId}/conversations`,
        {
          method: "POST",
          body: JSON.stringify({
            type: "direct",
            title: `Chat con ${agent.name}`,
            agent_ids: [agent.id],
          }),
        }
      );
      onCreated(conv);
      onClose();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear el chat 1:1");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCreateGroup(e: FormEvent) {
    e.preventDefault();
    if (!projectId || !groupTitle.trim() || groupAgentIds.length < 2) return;
    onError(null);
    setSubmitting(true);
    try {
      const conv = await apiFetch<Conversation>(
        `/api/v1/projects/${projectId}/conversations`,
        {
          method: "POST",
          body: JSON.stringify({
            type: "group",
            title: groupTitle.trim(),
            instructions: groupInstructions.trim(),
            chat_mode: groupChatMode,
            agent_ids: groupAgentIds,
            coordinator_agent_id: groupCoordinatorId || null,
            allow_agent_to_agent: groupAllowAgentToAgent,
            max_agent_hops: groupMaxAgentHops,
            source_conversation_id: groupSourceConvId || null,
          }),
        }
      );
      setGroupTitle("");
      setGroupInstructions("");
      setGroupChatMode("natural");
      setGroupSourceConvId("");
      setGroupAgentIds([]);
      setGroupCoordinatorId("");
      setGroupAllowAgentToAgent(true);
      setGroupMaxAgentHops(6);
      onCreated(conv);
      onClose();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear la sala grupal");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      data-dialog-overlay="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-conv-modal-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg max-h-[90vh] overflow-y-auto scrollbar-thin rounded-2xl border border-border-strong bg-elevated p-5 shadow-2xl space-y-4 text-foreground"
      >
        <div className="flex items-center justify-between gap-3">
          <h2 id="create-conv-modal-title" className="text-sm font-semibold text-foreground">
            Nueva conversación
          </h2>
          <button
            type="button"
            aria-label="Cerrar modal de nueva conversación"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-1.5 rounded-xl border border-border-subtle bg-surface p-1">
          <button
            type="button"
            disabled={!canCreateGroup}
            onClick={() => setMode("group")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer disabled:opacity-40 ${
              mode === "group"
                ? "bg-elevated text-foreground shadow-xs border border-border-subtle"
                : "text-muted hover:text-foreground"
            }`}
          >
            <Users className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Sala grupal</span>
          </button>
          <button
            type="button"
            onClick={() => setMode("direct")}
            className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
              mode === "direct"
                ? "bg-elevated text-foreground shadow-xs border border-border-subtle"
                : "text-muted hover:text-foreground"
            }`}
          >
            <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Chat 1:1</span>
          </button>
        </div>

        {agents.length === 0 ? (
          <p className="text-xs text-muted py-4 text-center">
            Creá al menos un bot en este proyecto antes de iniciar una conversación.
          </p>
        ) : mode === "direct" ? (
          <div className="space-y-2">
            <p className="text-xs text-muted">Elegí un bot para abrir un nuevo hilo 1:1:</p>
            <div className="space-y-1.5 max-h-72 overflow-y-auto scrollbar-thin">
              {agents.map((a) => (
                <button
                  key={a.id}
                  type="button"
                  disabled={submitting}
                  onClick={() => void handleCreateDirect(a)}
                  className="w-full text-left rounded-xl border border-border-subtle bg-surface px-3 py-2.5 text-xs text-foreground hover:border-border-strong hover:bg-canvas transition-colors cursor-pointer flex items-center justify-between gap-2.5 disabled:opacity-50"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <BotAvatar
                      slug={a.slug}
                      name={a.name}
                      color={a.avatar_color}
                      shape={a.avatar_shape}
                      status={a.observable_status}
                      size="sm"
                    />
                    <div className="min-w-0">
                      <p className="font-medium truncate">{a.name}</p>
                      <p className="text-[11px] text-muted truncate font-mono">
                        @{a.slug} · {a.model_id}
                      </p>
                    </div>
                  </div>
                  <span className="text-[11px] font-medium text-muted shrink-0">Iniciar</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <form onSubmit={handleCreateGroup} className="space-y-3">
            <input
              aria-label="Nombre de la sala grupal"
              value={groupTitle}
              onChange={(e) => setGroupTitle(e.target.value)}
              placeholder="Nombre de la sala grupal..."
              className={inputBase}
              required
            />
            <textarea
              aria-label="Instrucciones o propósito de la sala"
              value={groupInstructions}
              onChange={(e) => setGroupInstructions(e.target.value)}
              rows={2}
              placeholder="Propósito / instrucciones de la sala (opcional)..."
              className={inputBase}
            />
            <select
              aria-label="Modo de dinámica grupal"
              value={groupChatMode}
              onChange={(e) => setGroupChatMode(e.target.value as "natural" | "guided_debate")}
              className={inputBase}
            >
              <option value="natural">Modo: Equipo natural (rápido, sin eco)</option>
              <option value="guided_debate">Modo: Debate guiado (Turn Director)</option>
            </select>

            <div className="space-y-1.5">
              <p className="text-[11px] font-medium text-secondary">Participantes (mín. 2):</p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 max-h-44 overflow-y-auto scrollbar-thin">
                {agents.map((a) => {
                  const checked = groupAgentIds.includes(a.id);
                  return (
                    <label
                      key={a.id}
                      className={`flex items-center gap-2 rounded-xl border px-2.5 py-2 text-xs cursor-pointer transition-colors ${
                        checked
                          ? "border-border-strong bg-surface text-foreground font-medium"
                          : "border-border-subtle bg-surface/50 text-secondary hover:bg-surface"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleGroupAgent(a.id)}
                      />
                      <BotAvatar
                        slug={a.slug}
                        name={a.name}
                        color={a.avatar_color}
                        shape={a.avatar_shape}
                        size="xs"
                      />
                      <span className="truncate">
                        {a.name} (@{a.slug})
                      </span>
                    </label>
                  );
                })}
              </div>
            </div>

            <select
              aria-label="Coordinador de sala grupal"
              value={groupCoordinatorId}
              onChange={(e) => setGroupCoordinatorId(e.target.value)}
              className={inputBase}
            >
              <option value="">Sin coordinador (router rápido / @menciones)</option>
              {groupAgentIds.map((id) => {
                const a = agentsById[id];
                return a ? (
                  <option key={id} value={id}>
                    Coordinador: @{a.slug}
                  </option>
                ) : null;
              })}
            </select>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={groupAllowAgentToAgent}
                  onChange={(e) => setGroupAllowAgentToAgent(e.target.checked)}
                />
                <span>Permitir diálogo entre agentes</span>
              </label>
              {groupAllowAgentToAgent && (
                <select
                  aria-label="Máximo de turnos entre agentes"
                  value={groupMaxAgentHops}
                  onChange={(e) => setGroupMaxAgentHops(Number(e.target.value))}
                  className="rounded-xl border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground focus:border-accent"
                >
                  {[4, 6, 8, 12, 16, 24].map((n) => (
                    <option key={n} value={n}>
                      Máx. {n} turnos
                    </option>
                  ))}
                </select>
              )}
            </div>

            {conversations.length > 0 && (
              <select
                aria-label="Traer contexto de otra sala (opcional)"
                value={groupSourceConvId}
                onChange={(e) => setGroupSourceConvId(e.target.value)}
                className={inputBase}
              >
                <option value="">Sin contexto importado de otra sala</option>
                {conversations.map((c) => (
                  <option key={c.id} value={c.id}>
                    Traer resumen de: {c.title}
                  </option>
                ))}
              </select>
            )}

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-border-subtle">
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl border border-border-strong bg-surface px-4 py-2 text-xs font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer"
              >
                Cancelar
              </button>
              <button
                type="submit"
                disabled={submitting || groupAgentIds.length < 2 || !groupTitle.trim()}
                className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
              >
                {submitting ? "Creando..." : "Crear sala grupal"}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
