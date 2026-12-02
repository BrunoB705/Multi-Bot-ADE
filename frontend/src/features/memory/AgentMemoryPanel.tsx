"use client";

import { BookMarked, Brain, Check, History, Pencil, Plus, Sparkles, Trash2, X } from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  AgentEpisodicNoteItem,
  AgentMemoryItem,
  AgentProfile,
  apiFetch,
  Conversation,
} from "@/lib/api";

interface AgentMemoryPanelProps {
  projectId: string;
  agents: AgentProfile[];
  defaultAgentId?: string | null;
  pendingMemory: AgentMemoryItem[];
  activeConversation?: Conversation | null;
  compact?: boolean;
  onRefresh: () => Promise<void> | void;
  onError: (msg: string | null) => void;
}

const MAX_MEMORY_CHARS = 4000;

const inputClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export function AgentMemoryPanel({
  projectId,
  agents,
  defaultAgentId,
  pendingMemory,
  activeConversation,
  compact = false,
  onRefresh,
  onError,
}: AgentMemoryPanelProps) {
  const [selectedAgentId, setSelectedAgentId] = useState<string>("");
  const [entries, setEntries] = useState<AgentMemoryItem[]>([]);
  const [loading, setLoading] = useState(false);

  const [newKey, setNewKey] = useState("");
  const [newContent, setNewContent] = useState("");
  const [proposalDrafts, setProposalDrafts] = useState<Record<string, string>>({});
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [editingContent, setEditingContent] = useState("");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [episodicNotes, setEpisodicNotes] = useState<AgentEpisodicNoteItem[]>([]);
  const [consolidatingEpisodic, setConsolidatingEpisodic] = useState(false);

  useEffect(() => {
    if (agents.length === 0) {
      setSelectedAgentId("");
      return;
    }
    if (selectedAgentId && agents.some((a) => a.id === selectedAgentId)) {
      return;
    }
    if (defaultAgentId && agents.some((a) => a.id === defaultAgentId)) {
      setSelectedAgentId(defaultAgentId);
      return;
    }
    setSelectedAgentId(agents[0].id);
  }, [agents, defaultAgentId, selectedAgentId]);

  const loadAgentMemory = useCallback(async () => {
    if (!selectedAgentId) {
      setEntries([]);
      return;
    }
    setLoading(true);
    try {
      const list = await apiFetch<AgentMemoryItem[]>(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/memory`
      );
      setEntries(list);
      setProposalDrafts((prev) => {
        const next: Record<string, string> = {};
        for (const item of list) {
          if (item.status === "pending") {
            next[item.key] = prev[item.key] ?? item.content;
          }
        }
        return next;
      });
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo cargar la memoria del agente");
    } finally {
      setLoading(false);
    }
  }, [projectId, selectedAgentId, onError]);

  const loadEpisodicNotes = useCallback(async () => {
    if (!selectedAgentId) {
      setEpisodicNotes([]);
      return;
    }
    try {
      const list = await apiFetch<AgentEpisodicNoteItem[]>(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/episodic-notes`
      );
      setEpisodicNotes(list);
    } catch {
      setEpisodicNotes([]);
    }
  }, [projectId, selectedAgentId]);

  useEffect(() => {
    void loadAgentMemory();
    void loadEpisodicNotes();
  }, [loadAgentMemory, loadEpisodicNotes, pendingMemory]);

  async function handleConsolidateEpisodic() {
    if (!selectedAgentId) return;
    setConsolidatingEpisodic(true);
    onError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/episodic-notes/consolidate`,
        { method: "POST" }
      );
      await loadEpisodicNotes();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo consolidar el diario episódico");
    } finally {
      setConsolidatingEpisodic(false);
    }
  }

  async function handleDeleteEpisodicNote(dateKey: string) {
    if (!selectedAgentId) return;
    onError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/episodic-notes/${encodeURIComponent(
          dateKey
        )}`,
        { method: "DELETE" }
      );
      await loadEpisodicNotes();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la nota episódica");
    }
  }

  const selectedAgent = agents.find((a) => a.id === selectedAgentId) ?? null;
  const pendingEntries = entries.filter((e) => e.status === "pending");
  const approvedEntries = entries.filter((e) => e.status === "approved");
  const otherPendingCount = pendingMemory.filter((m) => m.agent_id !== selectedAgentId).length;

  const formattedChars = approvedEntries.reduce((acc, entry, idx) => {
    const lineLen = `- ${entry.key}: ${entry.content}`.length + (idx > 0 ? 1 : 0);
    return acc + lineLen;
  }, 0);
  const usageRatio = Math.min(100, Math.round((formattedChars / MAX_MEMORY_CHARS) * 100));

  async function handleAddFact(e: FormEvent) {
    e.preventDefault();
    if (!selectedAgentId || !newKey.trim() || !newContent.trim()) return;
    onError(null);
    setBusyKey(newKey.trim());
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/memory/${encodeURIComponent(
          newKey.trim()
        )}`,
        {
          method: "PUT",
          body: JSON.stringify({ content: newContent.trim() }),
        }
      );
      setNewKey("");
      setNewContent("");
      await loadAgentMemory();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el hecho en memoria");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleApproveProposal(key: string) {
    if (!selectedAgentId) return;
    const draft = (proposalDrafts[key] ?? "").trim();
    if (!draft) return;
    onError(null);
    setBusyKey(key);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/memory/${encodeURIComponent(
          key
        )}/approve`,
        {
          method: "POST",
          body: JSON.stringify({ content: draft }),
        }
      );
      await loadAgentMemory();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo aprobar la propuesta");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleRejectProposal(key: string) {
    if (!selectedAgentId) return;
    onError(null);
    setBusyKey(key);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/memory/${encodeURIComponent(
          key
        )}/reject`,
        { method: "POST" }
      );
      await loadAgentMemory();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo rechazar la propuesta");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleSaveEdit(key: string) {
    if (!selectedAgentId || !editingContent.trim()) return;
    onError(null);
    setBusyKey(key);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/memory/${encodeURIComponent(
          key
        )}`,
        {
          method: "PUT",
          body: JSON.stringify({ content: editingContent.trim() }),
        }
      );
      setEditingKey(null);
      setEditingContent("");
      await loadAgentMemory();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar la memoria");
    } finally {
      setBusyKey(null);
    }
  }

  async function handleDeleteEntry(key: string) {
    if (!selectedAgentId) return;
    onError(null);
    setBusyKey(key);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${selectedAgentId}/memory/${encodeURIComponent(
          key
        )}`,
        { method: "DELETE" }
      );
      await loadAgentMemory();
      await onRefresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la entrada");
    } finally {
      setBusyKey(null);
    }
  }

  return (
    <div
      className={`flex-1 overflow-y-auto scrollbar-thin ${
        compact ? "p-3.5 space-y-4" : "p-6 space-y-6 max-w-4xl"
      }`}
    >
      <section
        className={`rounded-2xl border border-border-subtle bg-surface space-y-4 shadow-sm ${
          compact ? "p-3.5" : "p-5"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Brain className="h-5 w-5 text-accent" aria-hidden="true" />
            <div>
              <h2 className="text-sm font-semibold text-foreground">Qué sabe este agente</h2>
              <p className="text-xs text-muted">
                Hechos durables aprobados y propuestas pendientes de revisión humana.
              </p>
            </div>
          </div>

          {agents.length > 0 && (
            <select
              aria-label="Agente seleccionado"
              value={selectedAgentId}
              onChange={(e) => {
                setEditingKey(null);
                setSelectedAgentId(e.target.value);
              }}
              className="rounded-xl border border-border-strong bg-input px-3 py-1.5 text-xs font-medium text-foreground focus:border-accent"
            >
              {agents.map((a) => {
                const count = pendingMemory.filter((m) => m.agent_id === a.id).length;
                return (
                  <option key={a.id} value={a.id}>
                    {a.name} (@{a.slug}){count > 0 ? ` · ${count} pendiente(s)` : ""}
                  </option>
                );
              })}
            </select>
          )}
        </div>

        {otherPendingCount > 0 && (
          <div className="rounded-xl border border-amber-300/60 bg-amber-50/70 dark:border-amber-500/35 dark:bg-amber-500/10 px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-amber-900 dark:text-amber-200">
              Hay {otherPendingCount} propuesta(s) pendiente(s) en otro(s) agente(s) del proyecto.
            </span>
            <div className="flex flex-wrap gap-1.5">
              {agents
                .filter(
                  (a) =>
                    a.id !== selectedAgentId &&
                    pendingMemory.some((m) => m.agent_id === a.id)
                )
                .map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => setSelectedAgentId(a.id)}
                    className="rounded-lg border border-amber-400/70 bg-surface px-2 py-0.5 text-xs font-medium text-foreground hover:bg-elevated cursor-pointer"
                  >
                    Ver @{a.slug}
                  </button>
                ))}
            </div>
          </div>
        )}

        {selectedAgent && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="text-secondary">
                Uso del bloque privado para <strong>@{selectedAgent.slug}</strong>
              </span>
              <span className="font-mono text-muted">
                {formattedChars} / {MAX_MEMORY_CHARS} caracteres
              </span>
            </div>
            <div className="h-1.5 w-full rounded-full bg-elevated overflow-hidden">
              <div
                className={`h-full transition-all ${
                  usageRatio >= 90 ? "bg-amber-500" : "bg-accent"
                }`}
                style={{ width: `${usageRatio}%` }}
              />
            </div>
          </div>
        )}
      </section>

      {selectedAgent && (
        <section className="rounded-2xl border border-border-subtle bg-surface p-5 space-y-3 shadow-sm">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-secondary">
              Propuestas pendientes ({pendingEntries.length})
            </h3>
            {loading && <span className="text-xs text-muted">Actualizando...</span>}
          </div>

          {pendingEntries.length === 0 ? (
            <p className="text-xs text-muted">
              Este agente no tiene propuestas pendientes de aprobación.
            </p>
          ) : (
            <ul className="space-y-3">
              {pendingEntries.map((entry) => (
                <li
                  key={entry.id}
                  className="rounded-xl border border-amber-300/70 bg-amber-50/40 dark:border-amber-500/35 dark:bg-amber-500/5 p-3.5 space-y-2.5"
                >
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-mono font-semibold text-foreground">{entry.key}</span>
                    <span className="rounded-full border border-amber-300 bg-amber-100/80 dark:border-amber-500/40 dark:bg-amber-500/20 px-2 py-0.5 text-[11px] font-medium text-amber-800 dark:text-amber-200">
                      Pendiente de aprobación
                    </span>
                  </div>
                  <textarea
                    aria-label={`Editar propuesta ${entry.key}`}
                    rows={2}
                    value={proposalDrafts[entry.key] ?? entry.content}
                    onChange={(e) =>
                      setProposalDrafts((prev) => ({ ...prev, [entry.key]: e.target.value }))
                    }
                    className={inputClass}
                  />
                  <div className="flex items-center justify-end gap-2">
                    <button
                      type="button"
                      disabled={busyKey === entry.key}
                      onClick={() => void handleRejectProposal(entry.key)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-xs font-medium text-secondary hover:text-danger hover:border-red-300 transition-colors cursor-pointer disabled:opacity-40"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Rechazar</span>
                    </button>
                    <button
                      type="button"
                      disabled={
                        busyKey === entry.key || !(proposalDrafts[entry.key] ?? entry.content).trim()
                      }
                      onClick={() => void handleApproveProposal(entry.key)}
                      className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer disabled:opacity-40"
                    >
                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Aprobar y activar</span>
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {selectedAgent && (
        <section className="rounded-2xl border border-border-subtle bg-surface p-5 space-y-4 shadow-sm">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-secondary">
            Memoria aprobada activa ({approvedEntries.length})
          </h3>

          <form
            onSubmit={handleAddFact}
            className={`grid gap-2 ${compact ? "grid-cols-1" : "grid-cols-1 md:grid-cols-4"}`}
          >
            <input
              aria-label="Nueva clave de memoria"
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              placeholder="Clave (ej: deploy_target)"
              className={inputClass}
            />
            <input
              aria-label="Nuevo contenido de memoria"
              value={newContent}
              onChange={(e) => setNewContent(e.target.value)}
              placeholder="Hecho durable (ej: El deploy usa Fly.io)"
              className={compact ? inputClass : `${inputClass} md:col-span-2`}
            />
            <button
              type="submit"
              disabled={!newKey.trim() || !newContent.trim() || busyKey !== null}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Agregar hecho</span>
            </button>
          </form>

          {approvedEntries.length === 0 ? (
            <p className="text-xs text-muted">
              No hay hechos aprobados todavía para @{selectedAgent.slug}.
            </p>
          ) : (
            <ul className="space-y-2">
              {approvedEntries.map((entry) => {
                const isEditing = editingKey === entry.key;
                return (
                  <li
                    key={entry.id}
                    className="rounded-xl border border-border-subtle bg-elevated px-3.5 py-2.5 text-xs space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-semibold text-foreground">
                            {entry.key}
                          </span>
                          <span className="rounded-full border border-border-subtle bg-surface px-2 py-0.5 text-[10px] text-muted">
                            {entry.source === "agent_proposal" ? "Propuesta aprobada" : "Manual"}
                          </span>
                        </div>
                        {!isEditing && (
                          <p className="text-secondary whitespace-pre-wrap">{entry.content}</p>
                        )}
                      </div>
                      {!isEditing && (
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            aria-label={`Editar memoria ${entry.key}`}
                            onClick={() => {
                              setEditingKey(entry.key);
                              setEditingContent(entry.content);
                            }}
                            className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
                          >
                            <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            aria-label={`Eliminar memoria ${entry.key}`}
                            disabled={busyKey === entry.key}
                            onClick={() => void handleDeleteEntry(entry.key)}
                            className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 dark:hover:bg-red-500/10 transition-colors cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        </div>
                      )}
                    </div>

                    {isEditing && (
                      <div className="space-y-2">
                        <textarea
                          aria-label={`Editar contenido ${entry.key}`}
                          rows={2}
                          value={editingContent}
                          onChange={(e) => setEditingContent(e.target.value)}
                          className={inputClass}
                        />
                        <div className="flex items-center justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingKey(null);
                              setEditingContent("");
                            }}
                            className="rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-xs font-medium text-secondary hover:text-foreground cursor-pointer"
                          >
                            Cancelar
                          </button>
                          <button
                            type="button"
                            disabled={!editingContent.trim() || busyKey === entry.key}
                            onClick={() => void handleSaveEdit(entry.key)}
                            className="rounded-lg bg-accent px-3 py-1 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
                          >
                            Guardar
                          </button>
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

      {selectedAgentId && (
        <section className="rounded-2xl border border-border-subtle bg-surface p-5 space-y-3 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-secondary">
              <BookMarked className="h-4 w-4 text-accent" aria-hidden="true" />
              <span>Diario Episódico ({episodicNotes.length})</span>
            </div>
            <button
              type="button"
              disabled={consolidatingEpisodic}
              onClick={() => void handleConsolidateEpisodic()}
              className="inline-flex items-center gap-1 rounded-xl border border-accent/40 bg-accent/10 px-2.5 py-1 text-[11px] font-semibold text-accent hover:bg-accent/20 disabled:opacity-50 cursor-pointer"
            >
              <Sparkles className="h-3 w-3" aria-hidden="true" />
              <span>{consolidatingEpisodic ? "Consolidando..." : "Consolidar hoy"}</span>
            </button>
          </div>
          {episodicNotes.length === 0 ? (
            <p className="text-xs text-muted">
              Todavía no hay notas episódicas para este agente. Usá &quot;Consolidar hoy&quot; para
              resumir los turnos completados del día.
            </p>
          ) : (
            <ul className="space-y-2">
              {episodicNotes.map((note) => (
                <li
                  key={note.id}
                  className="rounded-xl border border-border-subtle bg-elevated p-3 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-foreground">
                      {note.date_key}
                    </span>
                    <button
                      type="button"
                      aria-label={`Eliminar nota episódica ${note.date_key}`}
                      onClick={() => void handleDeleteEpisodicNote(note.date_key)}
                      className="rounded p-1 text-muted hover:text-red-500 cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                  <p className="text-xs text-secondary whitespace-pre-wrap leading-relaxed">
                    {note.summary_md}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {activeConversation?.summary_text && (
        <section className="rounded-2xl border border-border-subtle bg-surface p-5 space-y-2 shadow-sm">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-secondary">
            <History className="h-4 w-4 text-accent" aria-hidden="true" />
            <span>Resumen compactado de la conversación activa ({activeConversation.title})</span>
          </div>
          <p className="text-xs text-secondary whitespace-pre-wrap leading-relaxed">
            {activeConversation.summary_text}
          </p>
        </section>
      )}
    </div>
  );
}
