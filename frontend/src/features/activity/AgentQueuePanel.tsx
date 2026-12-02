"use client";

import { ArrowDown, ArrowUp, ListOrdered, Pause, Play, RefreshCw, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { AgentProfile, AgentQueueOut, apiFetch } from "@/lib/api";

interface AgentQueuePanelProps {
  projectId: string;
  agents: AgentProfile[];
  onQueueChanged?: () => void;
}

export function AgentQueuePanel({ projectId, agents, onQueueChanged }: AgentQueuePanelProps) {
  const [selectedAgentId, setSelectedAgentId] = useState<string>("");
  const [queue, setQueue] = useState<AgentQueueOut | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!selectedAgentId && agents.length > 0) {
      const withQueue = agents.find((a) => (a.queued_count ?? 0) > 0 || a.queue_paused);
      setSelectedAgentId((withQueue ?? agents[0]).id);
    }
  }, [agents, selectedAgentId]);

  const loadQueue = useCallback(async () => {
    if (!selectedAgentId) {
      setQueue(null);
      return;
    }
    setLoading(true);
    try {
      const data = await apiFetch<AgentQueueOut>(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/queue`
      );
      setQueue(data);
    } catch {
      setQueue(null);
    } finally {
      setLoading(false);
    }
  }, [projectId, selectedAgentId]);

  useEffect(() => {
    void loadQueue();
  }, [loadQueue]);

  async function togglePause() {
    if (!selectedAgentId || !queue) return;
    setBusy(true);
    try {
      const action = queue.paused ? "resume" : "pause";
      const next = await apiFetch<AgentQueueOut>(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/queue/${action}`,
        { method: "POST" }
      );
      setQueue(next);
      onQueueChanged?.();
    } finally {
      setBusy(false);
    }
  }

  async function moveItem(index: number, delta: -1 | 1) {
    if (!selectedAgentId || !queue) return;
    const nextIdx = index + delta;
    if (nextIdx < 0 || nextIdx >= queue.queued_items.length) return;
    const ids = queue.queued_items.map((i) => i.run_id);
    const [moved] = ids.splice(index, 1);
    ids.splice(nextIdx, 0, moved);
    setBusy(true);
    try {
      const next = await apiFetch<AgentQueueOut>(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/queue/reorder`,
        {
          method: "PATCH",
          body: JSON.stringify({ run_ids: ids }),
        }
      );
      setQueue(next);
    } finally {
      setBusy(false);
    }
  }

  async function cancelItem(runId: string) {
    if (!selectedAgentId) return;
    setBusy(true);
    try {
      const next = await apiFetch<AgentQueueOut>(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/queue/${runId}`,
        { method: "DELETE" }
      );
      setQueue(next);
      onQueueChanged?.();
    } finally {
      setBusy(false);
    }
  }

  if (agents.length === 0) return null;

  return (
    <section className="rounded-2xl border border-border-subtle bg-surface p-3.5 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <ListOrdered className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <h3 className="text-xs font-semibold text-foreground">Cola FIFO por Agente</h3>
          {queue?.paused && (
            <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-600 dark:text-amber-300">
              Pausada
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          <select
            aria-label="Agente para inspeccionar cola"
            value={selectedAgentId}
            onChange={(e) => setSelectedAgentId(e.target.value)}
            className="rounded-lg border border-border-strong bg-input px-2 py-1 text-[11px] text-foreground focus:border-accent"
          >
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                @{a.slug}
                {a.queue_paused ? " (pausada)" : ""}
                {(a.queued_count ?? 0) > 0 ? ` [${a.queued_count}]` : ""}
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={loading}
            title="Refrescar cola"
            onClick={() => void loadQueue()}
            className="rounded-lg border border-border-strong bg-elevated p-1 text-muted hover:text-foreground cursor-pointer"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          </button>
          <button
            type="button"
            disabled={busy || !queue}
            onClick={() => void togglePause()}
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium cursor-pointer disabled:opacity-50 ${
              queue?.paused
                ? "bg-emerald-600 text-white hover:bg-emerald-500"
                : "border border-border-strong bg-elevated text-secondary hover:text-foreground"
            }`}
          >
            {queue?.paused ? (
              <>
                <Play className="h-3 w-3" aria-hidden="true" />
                <span>Reanudar</span>
              </>
            ) : (
              <>
                <Pause className="h-3 w-3" aria-hidden="true" />
                <span>Pausar</span>
              </>
            )}
          </button>
        </div>
      </div>

      {queue?.running_run && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 px-2.5 py-1.5 text-[11px] flex items-center justify-between gap-2">
          <span className="font-medium text-emerald-700 dark:text-emerald-300 truncate">
            Ejecutando ahora: {queue.running_run.trigger_type}
          </span>
          <span className="font-mono text-[10px] text-muted">{queue.running_run.id.slice(0, 8)}</span>
        </div>
      )}

      {!queue || queue.queued_items.length === 0 ? (
        <p className="text-[11px] text-muted">No hay turnos en espera para este agente.</p>
      ) : (
        <ul className="space-y-1.5">
          {queue.queued_items.map((item, idx) => (
            <li
              key={item.run_id}
              className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-2.5 py-1.5 text-xs"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-[10px] text-muted">#{idx + 1}</span>
                  <span className="font-medium text-foreground truncate">{item.preview}</span>
                </div>
                <span className="font-mono text-[10px] text-muted">
                  {item.trigger_type} · prio {item.priority}
                </span>
              </div>
              <div className="flex items-center gap-0.5 shrink-0">
                <button
                  type="button"
                  disabled={busy || idx === 0}
                  aria-label="Subir prioridad en cola"
                  onClick={() => void moveItem(idx, -1)}
                  className="rounded p-1 text-muted hover:text-foreground disabled:opacity-30 cursor-pointer"
                >
                  <ArrowUp className="h-3 w-3" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  disabled={busy || idx === queue.queued_items.length - 1}
                  aria-label="Bajar prioridad en cola"
                  onClick={() => void moveItem(idx, 1)}
                  className="rounded p-1 text-muted hover:text-foreground disabled:opacity-30 cursor-pointer"
                >
                  <ArrowDown className="h-3 w-3" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  disabled={busy}
                  aria-label="Cancelar turno en cola"
                  onClick={() => void cancelItem(item.run_id)}
                  className="rounded p-1 text-muted hover:text-red-500 cursor-pointer"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
