"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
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
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function VoiceCallPanel({
  projectId,
  conversations,
  agents,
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
    <div className="flex-1 overflow-y-auto p-6 space-y-6">
      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Sala de Voz en Tiempo Real (LiveKit-ready)
        </h2>
        {!activeSession ? (
          <form onSubmit={handleStartCall} className="flex gap-2">
            <select
              value={selectedConvId || conversations[0]?.id || ""}
              onChange={(e) => setSelectedConvId(e.target.value)}
              className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs"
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
              className="rounded bg-purple-500 px-4 py-1.5 text-xs font-medium text-slate-950 disabled:opacity-40"
            >
              Iniciar llamada
            </button>
          </form>
        ) : (
          <div className="space-y-3">
            <div className="flex items-center justify-between rounded-lg border border-purple-500/30 bg-purple-500/10 p-3 text-xs">
              <div>
                <p className="font-semibold text-purple-200">
                  En llamada · Sala {activeSession.room_name} ({activeSession.mode})
                </p>
                <p className="text-purple-300/80">
                  Agentes conectados:{" "}
                  {activeSession.participant_agent_ids
                    .map((id) => `@${agentsById[id]?.slug || id.slice(0, 6)}`)
                    .join(", ")}
                </p>
              </div>
              <button
                onClick={() => void handleEndCall(activeSession.id)}
                className="rounded bg-rose-500 px-3 py-1.5 text-xs font-medium text-slate-950"
              >
                Colgar
              </button>
            </div>

            <form onSubmit={handleUtterance} className="space-y-2">
              <div className="flex gap-2">
                <input
                  value={transcript}
                  onChange={(e) => setTranscript(e.target.value)}
                  placeholder="Transcripción / turno hablado (usá @slug en salas grupales)..."
                  className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-2 text-xs"
                />
                <button
                  type="submit"
                  className="rounded bg-sky-500 px-4 py-2 text-xs font-medium text-slate-950"
                >
                  Hablar
                </button>
              </div>
              <label className="flex items-center gap-1.5 text-[11px] text-slate-400">
                <input
                  type="checkbox"
                  checked={bargeIn}
                  onChange={(e) => setBargeIn(e.target.checked)}
                />
                <span>Permitir interrupción (barge-in) sobre corrida activa</span>
              </label>
              {feedback && <p className="text-xs text-sky-300">{feedback}</p>}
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
  onRefresh: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function RoutinesPanel({
  projectId,
  agents,
  onRefresh,
  onError,
}: RoutinesPanelProps) {
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [name, setName] = useState("");
  const [agentId, setAgentId] = useState("");
  const [intervalMinutes, setIntervalMinutes] = useState(60);
  const [instruction, setInstruction] = useState("");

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

  return (
    <div className="flex-1 overflow-y-auto p-6 space-y-6">
      <form
        onSubmit={handleCreate}
        className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-3"
      >
        <h2 className="text-sm font-semibold text-slate-100">Nueva Rutina Programada</h2>
        <div className="grid grid-cols-3 gap-2">
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Nombre (ej: Revisar errores diarios)"
            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <select
            value={agentId || agents[0]?.id || ""}
            onChange={(e) => setAgentId(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          >
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                @{a.slug}
              </option>
            ))}
          </select>
          <input
            type="number"
            min={1}
            max={10080}
            value={intervalMinutes}
            onChange={(e) => setIntervalMinutes(Number(e.target.value))}
            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
        </div>
        <textarea
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          rows={2}
          placeholder="Instrucción periódica que ejecutará el agente..."
          className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-2 text-xs"
        />
        <button
          type="submit"
          disabled={agents.length === 0}
          className="rounded bg-sky-500 px-4 py-1.5 text-xs font-medium text-slate-950 disabled:opacity-40"
        >
          Programar rutina
        </button>
      </form>

      <div className="space-y-2.5">
        {routines.map((r) => (
          <div
            key={r.id}
            className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 flex items-center justify-between text-xs"
          >
            <div className="space-y-1">
              <p className="font-semibold text-slate-100">
                {r.name}{" "}
                <span className="text-sky-400">
                  (@{agentsById[r.agent_id]?.slug || r.agent_id.slice(0, 6)})
                </span>
              </p>
              <p className="text-slate-400">
                Cada {r.interval_minutes} min · Estado: {r.is_enabled ? "Activa" : "Pausada"} ·
                Fallos consecutivos: {r.consecutive_failures}/{r.max_consecutive_failures}
              </p>
            </div>
            <div className="flex gap-2">
              <button
                onClick={() => void handleTrigger(r.id)}
                className="rounded bg-indigo-500 px-3 py-1.5 text-xs font-medium text-slate-950"
              >
                Ejecutar ahora
              </button>
              <button
                onClick={() => void handleToggle(r)}
                className="rounded border border-slate-700 px-3 py-1.5 text-xs text-slate-200"
              >
                {r.is_enabled ? "Pausar" : "Activar"}
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
