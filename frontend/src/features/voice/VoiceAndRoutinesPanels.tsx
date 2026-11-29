"use client";

import { Clock, Mic, Pause, Pencil, Phone, PhoneOff, Play, Trash2 } from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { useDialog } from "@/components/ThemedDialog";
import { getAgentColor } from "@/lib/agentColors";
import {
  AgentProfile,
  apiFetch,
  Conversation,
  RoutineItem,
  VoiceSessionItem,
} from "@/lib/api";

interface VoicePanelProps {
  projectId: string;
  conversations: Conversation[];
  agents: AgentProfile[];
  compact?: boolean;
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function VoiceCallPanel({
  projectId,
  conversations,
  agents,
  compact = false,
  onRefresh,
  onError,
}: VoicePanelProps) {
  const [sessions, setSessions] = useState<VoiceSessionItem[]>([]);
  const [selectedConvId, setSelectedConvId] = useState("");
  const [transcript, setTranscript] = useState("");
  const [bargeIn, setBargeIn] = useState(true);
  const [feedback, setFeedback] = useState<string | null>(null);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));
  const activeSession = sessions.find((s) => s.status === "active") || null;

  const loadSessions = useCallback(async () => {
    try {
      const list = await apiFetch<VoiceSessionItem[]>(
        `/api/v1/projects/${projectId}/voice/sessions`
      );
      setSessions(list);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Error al cargar sesiones de voz");
    }
  }, [projectId, onError]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  async function handleStartCall(e: FormEvent) {
    e.preventDefault();
    const convId = selectedConvId || conversations[0]?.id;
    if (!convId) return;
    onError(null);
    try {
      await apiFetch<VoiceSessionItem>(`/api/v1/projects/${projectId}/voice/sessions`, {
        method: "POST",
        body: JSON.stringify({ conversation_id: convId }),
      });
      await loadSessions();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo iniciar la llamada");
    }
  }

  async function handleUtterance(e: FormEvent) {
    e.preventDefault();
    if (!activeSession || !transcript.trim()) return;
    onError(null);
    setFeedback(null);
    try {
      const res = await apiFetch<{
        interrupted_run_ids: string[];
        enqueued_run_ids: string[];
        routing_reason: string;
      }>(`/api/v1/projects/${projectId}/voice/sessions/${activeSession.id}/utterance`, {
        method: "POST",
        body: JSON.stringify({ transcript: transcript.trim(), interrupt_active: bargeIn }),
      });
      setTranscript("");
      setFeedback(
        `Turno enviado (${res.routing_reason}). Interrumpidas: ${res.interrupted_run_ids.length}, Encoladas: ${res.enqueued_run_ids.length}.`
      );
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo enviar el turno de voz");
    }
  }

  async function handleEndCall(sessionId: string) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/voice/sessions/${sessionId}/end`, {
        method: "POST",
      });
      await loadSessions();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo finalizar la llamada");
    }
  }

  return (
    <div
      className={`flex-1 overflow-y-auto scrollbar-thin ${
        compact ? "p-3.5 space-y-4" : "p-4 sm:p-6 space-y-6"
      }`}
    >
      <section
        className={`rounded-2xl border border-border-subtle bg-surface shadow-xs space-y-3 ${
          compact ? "p-3.5" : "p-5"
        }`}
      >
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Mic className="h-4 w-4 text-voice" aria-hidden="true" />
          <span>Sala de Voz en Tiempo Real (LiveKit-ready)</span>
        </h2>
        {!activeSession ? (
          <form
            onSubmit={handleStartCall}
            className={`flex gap-2 ${compact ? "flex-col" : "flex-col sm:flex-row"}`}
          >
            <select
              aria-label="Conversación para llamada de voz"
              value={selectedConvId || conversations[0]?.id || ""}
              onChange={(e) => setSelectedConvId(e.target.value)}
              className="flex-1 rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground focus:border-accent"
            >
              {conversations.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title} ({c.type})
                </option>
              ))}
            </select>
            <button
              type="submit"
              disabled={conversations.length === 0}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-voice px-4 py-2 text-xs font-semibold text-white disabled:opacity-40 transition-opacity cursor-pointer"
            >
              <Phone className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Iniciar llamada</span>
            </button>
          </form>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-purple-200 bg-purple-50 dark:border-purple-500/35 dark:bg-purple-500/10 p-3.5 text-xs">
              <div>
                <p className="font-semibold text-purple-900 dark:text-purple-200">
                  En llamada · Sala {activeSession.room_name} ({activeSession.mode})
                </p>
                <p className="text-purple-700 dark:text-purple-300 mt-0.5">
                  Agentes conectados:{" "}
                  {activeSession.participant_agent_ids
                    .map((id) => `@${agentsById[id]?.slug || id.slice(0, 6)}`)
                    .join(", ")}
                </p>
              </div>
              <button
                type="button"
                onClick={() => void handleEndCall(activeSession.id)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-danger px-3 py-2 text-xs font-semibold text-white cursor-pointer"
              >
                <PhoneOff className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Colgar</span>
              </button>
            </div>

            <form onSubmit={handleUtterance} className="space-y-2">
              <div className={`flex gap-2 ${compact ? "flex-col" : "flex-col sm:flex-row"}`}>
                <input
                  aria-label="Transcripción o turno hablado"
                  value={transcript}
                  onChange={(e) => setTranscript(e.target.value)}
                  placeholder="Transcripción / turno hablado (usá @slug en salas grupales)..."
                  className="flex-1 min-h-[44px] rounded-xl border border-border-strong bg-input px-3.5 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent"
                />
                <button
                  type="submit"
                  className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                >
                  Hablar
                </button>
              </div>
              <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={bargeIn}
                  onChange={(e) => setBargeIn(e.target.checked)}
                />
                <span>Permitir interrupción (barge-in) sobre corrida activa</span>
              </label>
              {feedback && (
                <p role="status" className="text-xs font-medium text-accent">
                  {feedback}
                </p>
              )}
            </form>
          </div>
        )}
      </section>
    </div>
  );
}

interface RoutinesPanelProps {
  projectId: string;
  agents: AgentProfile[];
  compact?: boolean;
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function RoutinesPanel({
  projectId,
  agents,
  compact = false,
  onRefresh,
  onError,
}: RoutinesPanelProps) {
  const { confirm } = useDialog();
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [name, setName] = useState("");
  const [agentId, setAgentId] = useState("");
  const [intervalMinutes, setIntervalMinutes] = useState(60);
  const [instruction, setInstruction] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editIntervalMinutes, setEditIntervalMinutes] = useState(60);
  const [editInstruction, setEditInstruction] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));

  const loadRoutines = useCallback(async () => {
    try {
      const list = await apiFetch<RoutineItem[]>(`/api/v1/projects/${projectId}/routines`);
      setRoutines(list);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Error al cargar rutinas");
    }
  }, [projectId, onError]);

  useEffect(() => {
    void loadRoutines();
  }, [loadRoutines]);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const targetAgent = agentId || agents[0]?.id;
    if (!targetAgent || !name.trim() || !instruction.trim()) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/routines`, {
        method: "POST",
        body: JSON.stringify({
          agent_id: targetAgent,
          name: name.trim(),
          instruction: instruction.trim(),
          interval_minutes: intervalMinutes,
        }),
      });
      setName("");
      setInstruction("");
      await loadRoutines();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear la rutina");
    }
  }

  async function handleToggle(r: RoutineItem) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/routines/${r.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_enabled: !r.is_enabled }),
      });
      await loadRoutines();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar la rutina");
    }
  }

  async function handleTrigger(routineId: string) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/routines/${routineId}/trigger`, {
        method: "POST",
      });
      await loadRoutines();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo disparar la rutina");
    }
  }

  async function handleDelete(r: RoutineItem) {
    const ok = await confirm({
      title: "Eliminar rutina",
      message: `¿Eliminar la rutina "${r.name}"? Esta acción no se puede deshacer.`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/routines/${r.id}`, {
        method: "DELETE",
      });
      await loadRoutines();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la rutina");
    }
  }

  function startEdit(r: RoutineItem) {
    setEditingId(r.id);
    setEditName(r.name);
    setEditIntervalMinutes(r.interval_minutes);
    setEditInstruction(r.instruction);
  }

  async function handleSaveEdit(e: FormEvent, routineId: string) {
    e.preventDefault();
    if (!editName.trim() || !editInstruction.trim()) return;
    setSavingEdit(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/routines/${routineId}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: editName.trim(),
          instruction: editInstruction.trim(),
          interval_minutes: editIntervalMinutes,
        }),
      });
      setEditingId(null);
      await loadRoutines();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar la rutina");
    } finally {
      setSavingEdit(false);
    }
  }

  return (
    <div
      className={`flex-1 overflow-y-auto scrollbar-thin ${
        compact ? "p-3.5 space-y-4" : "p-4 sm:p-6 space-y-6"
      }`}
    >
      <form
        onSubmit={handleCreate}
        className="rounded-2xl border border-border-subtle bg-surface p-4 shadow-xs space-y-3"
      >
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Clock className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Nueva Rutina Programada</span>
        </h2>
        <div className={`grid gap-2 ${compact ? "grid-cols-1" : "grid-cols-1 sm:grid-cols-3"}`}>
          <input
            aria-label="Nombre de la rutina"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Nombre (ej: Revisar errores diarios)"
            className="rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent"
          />
          <select
            aria-label="Agente asignado"
            value={agentId || agents[0]?.id || ""}
            onChange={(e) => setAgentId(e.target.value)}
            className="rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground focus:border-accent"
          >
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                @{a.slug}
              </option>
            ))}
          </select>
          <input
            aria-label="Intervalo en minutos"
            type="number"
            min={1}
            max={10080}
            value={intervalMinutes}
            onChange={(e) => setIntervalMinutes(Number(e.target.value))}
            className="rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground focus:border-accent"
          />
        </div>
        <textarea
          aria-label="Instrucción periódica"
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          rows={5}
          placeholder="Instrucción periódica que ejecutará el agente..."
          className="w-full min-h-[120px] resize-y rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent"
        />
        <button
          type="submit"
          disabled={agents.length === 0}
          className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
        >
          Programar rutina
        </button>
      </form>

      <div className="space-y-2.5">
        {routines.map((r) => {
          const ag = agentsById[r.agent_id];
          const agColor = getAgentColor(ag?.slug || r.agent_id);
          const isEditing = editingId === r.id;
          return (
            <div
              key={r.id}
              className="rounded-2xl border border-border-subtle bg-surface p-4 shadow-xs text-xs space-y-3"
            >
              <div
                className={`flex justify-between gap-3 ${
                  compact ? "flex-col" : "flex-col sm:flex-row sm:items-center"
                }`}
              >
                <div className="space-y-1">
                  <p className="flex items-center gap-1.5 font-semibold text-foreground">
                    <BotAvatar
                      slug={ag?.slug || r.agent_id}
                      name={ag?.name}
                      color={ag?.avatar_color}
                      size="xs"
                    />
                    <span>{r.name}</span>
                    <span className={`font-mono ${agColor.text}`}>
                      (@{ag?.slug || r.agent_id.slice(0, 6)})
                    </span>
                  </p>
                  <p className="text-muted">
                    Cada {r.interval_minutes} min · Estado: {r.is_enabled ? "Activa" : "Pausada"} ·{" "}
                    Ejecuciones:{" "}
                    <span className="font-mono text-foreground">{r.execution_count ?? 0}</span> ·{" "}
                    Fallos consecutivos: {r.consecutive_failures}/{r.max_consecutive_failures}
                    {r.last_status ? ` · Última: ${r.last_status}` : ""}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleTrigger(r.id)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                  >
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Ejecutar ahora</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => (isEditing ? setEditingId(null) : startEdit(r))}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3 py-2 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{isEditing ? "Cerrar" : "Editar"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleToggle(r)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3 py-2 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                  >
                    {r.is_enabled ? (
                      <>
                        <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Pausar</span>
                      </>
                    ) : (
                      <>
                        <Play className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Activar</span>
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    aria-label={`Eliminar rutina ${r.name}`}
                    onClick={() => void handleDelete(r)}
                    className="inline-flex items-center gap-1 rounded-xl border border-red-300 bg-red-50 dark:border-red-500/40 dark:bg-red-500/10 px-2.5 py-2 text-xs font-medium text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Eliminar</span>
                  </button>
                </div>
              </div>

              {isEditing && (
                <form
                  onSubmit={(e) => void handleSaveEdit(e, r.id)}
                  className="pt-3 border-t border-border-subtle space-y-2.5"
                >
                  <div className={`grid gap-2 ${compact ? "grid-cols-1" : "grid-cols-1 sm:grid-cols-2"}`}>
                    <input
                      aria-label={`Editar nombre de ${r.name}`}
                      value={editName}
                      onChange={(e) => setEditName(e.target.value)}
                      placeholder="Nombre de la rutina"
                      className="rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent"
                    />
                    <input
                      aria-label={`Editar intervalo de ${r.name}`}
                      type="number"
                      min={1}
                      max={10080}
                      value={editIntervalMinutes}
                      onChange={(e) => setEditIntervalMinutes(Number(e.target.value))}
                      className="rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground focus:border-accent"
                    />
                  </div>
                  <textarea
                    aria-label={`Editar instrucción de ${r.name}`}
                    value={editInstruction}
                    onChange={(e) => setEditInstruction(e.target.value)}
                    rows={5}
                    className="w-full min-h-[120px] resize-y rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent"
                  />
                  <div className="flex items-center gap-2">
                    <button
                      type="submit"
                      disabled={savingEdit || !editName.trim() || !editInstruction.trim()}
                      className="rounded-xl bg-accent px-3.5 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
                    >
                      {savingEdit ? "Guardando..." : "Guardar cambios"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditingId(null)}
                      className="rounded-xl border border-border-strong bg-surface px-3.5 py-1.5 text-xs font-medium text-secondary hover:text-foreground transition-colors cursor-pointer"
                    >
                      Cancelar
                    </button>
                  </div>
                </form>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
