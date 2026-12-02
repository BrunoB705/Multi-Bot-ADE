"use client";

import {
  Activity,
  Brain,
  Check,
  CheckSquare,
  Clock,
  FileText,
  Globe,
  Info,
  LayoutGrid,
  Mic,
  Trash2,
  X,
} from "lucide-react";
import { FormEvent, PointerEvent as ReactPointerEvent, useState } from "react";
import { WorkspaceTabId } from "@/components/TabInfoModal";
import { ActivityPanel } from "@/features/activity/ActivityPanel";
import { BrowserLivePanel } from "@/features/files/BrowserLivePanel";
import { FilesPanel } from "@/features/files/FilesPanel";
import { AgentMemoryPanel } from "@/features/memory/AgentMemoryPanel";
import { RoutinesPanel, VoiceCallPanel } from "@/features/voice/VoiceAndRoutinesPanels";
import {
  ActivityRunSummary,
  AgentMemoryItem,
  AgentProfile,
  ApprovalItem,
  BoardNoteItem,
  Conversation,
  Project,
  ProjectMetrics,
  TaskItem,
} from "@/lib/api";

export const RIGHT_PANEL_MIN_WIDTH = 340;
export const RIGHT_PANEL_MAX_WIDTH = 720;
export const RIGHT_PANEL_DEFAULT_WIDTH = 400;

export type InspectorTabId =
  | "pending"
  | "board"
  | "memory"
  | "activity"
  | "files"
  | "browser"
  | "routines"
  | "voice";

interface RightInspectorPanelProps {
  open: boolean;
  width: number;
  onWidthChange: (nextWidth: number) => void;
  activeTab: InspectorTabId;
  onSelectTab: (tab: InspectorTabId) => void;
  onClose: () => void;
  onOpenTabInfo: (tab: WorkspaceTabId) => void;
  activeProject: Project | null;
  activeConv: Conversation | null;
  agents: AgentProfile[];
  conversations: Conversation[];
  approvals: ApprovalItem[];
  tasks: TaskItem[];
  humanInputTasks: TaskItem[];
  pendingHumanCount: number;
  notes: BoardNoteItem[];
  visibleNotes: BoardNoteItem[];
  noteFilter: string;
  onNoteFilterChange: (next: string) => void;
  noteKind: "finding" | "decision" | "blocker" | "progress";
  onNoteKindChange: (next: "finding" | "decision" | "blocker" | "progress") => void;
  noteTitle: string;
  onNoteTitleChange: (next: string) => void;
  noteContent: string;
  onNoteContentChange: (next: string) => void;
  onCreateNote: (e: FormEvent) => void;
  onDeleteNote: (note: BoardNoteItem) => Promise<void>;
  newTaskTitle: string;
  onNewTaskTitleChange: (next: string) => void;
  onCreateTask: (e: FormEvent) => void;
  taskResponses: Record<string, string>;
  onTaskResponseChange: (taskId: string, next: string) => void;
  onRespondTask: (taskId: string) => Promise<void>;
  onDecideApproval: (appr: ApprovalItem, decision: "approved" | "rejected") => Promise<void>;
  pendingMemory: AgentMemoryItem[];
  activity: ActivityRunSummary[];
  metrics: ProjectMetrics | null;
  onCancelRun: (runId: string) => Promise<void>;
  onRefreshProject: () => Promise<void>;
  onError: (msg: string | null) => void;
}

const NOTE_KIND_BADGE: Record<string, string> = {
  finding:
    "bg-indigo-50 text-indigo-800 border-indigo-200 dark:bg-sky-500/15 dark:text-sky-300 dark:border-sky-500/35",
  decision:
    "bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-500/35",
  blocker:
    "bg-red-50 text-red-800 border-red-200 dark:bg-red-500/15 dark:text-red-300 dark:border-red-500/35",
  progress:
    "bg-cyan-50 text-cyan-800 border-cyan-200 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-500/35",
};

const inputBase =
  "rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export function RightInspectorPanel({
  open,
  width,
  onWidthChange,
  activeTab,
  onSelectTab,
  onClose,
  onOpenTabInfo,
  activeProject,
  activeConv,
  agents,
  conversations,
  approvals,
  tasks,
  humanInputTasks,
  pendingHumanCount,
  notes,
  visibleNotes,
  noteFilter,
  onNoteFilterChange,
  noteKind,
  onNoteKindChange,
  noteTitle,
  onNoteTitleChange,
  noteContent,
  onNoteContentChange,
  onCreateNote,
  onDeleteNote,
  newTaskTitle,
  onNewTaskTitleChange,
  onCreateTask,
  taskResponses,
  onTaskResponseChange,
  onRespondTask,
  onDecideApproval,
  pendingMemory,
  activity,
  metrics,
  onCancelRun,
  onRefreshProject,
  onError,
}: RightInspectorPanelProps) {
  const [isResizing, setIsResizing] = useState(false);
  const [filesCount, setFilesCount] = useState<number | undefined>(undefined);

  if (!open) return null;

  function handleResizeStart(e: ReactPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = width;
    setIsResizing(true);
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const maxAllowed = Math.min(
      RIGHT_PANEL_MAX_WIDTH,
      Math.max(RIGHT_PANEL_MIN_WIDTH, window.innerWidth - 420)
    );

    const onPointerMove = (ev: PointerEvent) => {
      const next = Math.round(
        Math.min(maxAllowed, Math.max(RIGHT_PANEL_MIN_WIDTH, startWidth + (startX - ev.clientX)))
      );
      onWidthChange(next);
    };

    const onPointerUp = () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      setIsResizing(false);
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
    };

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
  }

  const tabs: Array<{
    id: InspectorTabId;
    label: string;
    infoName: string;
    icon: typeof CheckSquare;
    badge?: number;
    badgeTone?: "amber" | "neutral";
  }> = [
    {
      id: "pending",
      label: "Tareas",
      infoName: "Pending & Tasks",
      icon: CheckSquare,
      badge: pendingHumanCount > 0 ? pendingHumanCount : undefined,
      badgeTone: "amber",
    },
    {
      id: "board",
      label: "Board",
      infoName: "Board",
      icon: LayoutGrid,
      badge: notes.length > 0 ? notes.length : undefined,
      badgeTone: "neutral",
    },
    {
      id: "memory",
      label: "Memoria",
      infoName: "Memory",
      icon: Brain,
      badge: pendingMemory.length > 0 ? pendingMemory.length : undefined,
      badgeTone: "amber",
    },
    {
      id: "activity",
      label: "Activity",
      infoName: "Activity & Metrics",
      icon: Activity,
    },
    {
      id: "files",
      label: "Archivos",
      infoName: "Archivos y Reportes",
      icon: FileText,
      badge: filesCount && filesCount > 0 ? filesCount : undefined,
      badgeTone: "neutral",
    },
    {
      id: "browser",
      label: "Browser",
      infoName: "Browser en Vivo",
      icon: Globe,
    },
    {
      id: "routines",
      label: "Rutinas",
      infoName: "Routines",
      icon: Clock,
    },
    {
      id: "voice",
      label: "Voz",
      infoName: "Voice",
      icon: Mic,
    },
  ];

  const activeMeta = tabs.find((t) => t.id === activeTab) ?? tabs[0];
  const compact = width < 520;

  const panelBody = (
    <div className="flex h-full flex-col bg-surface text-foreground">
      {/* Header del panel derecho */}
      <div className="h-12 shrink-0 px-3.5 border-b border-border-subtle flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <activeMeta.icon className="h-4 w-4 text-muted shrink-0" aria-hidden="true" />
          <span className="text-xs font-semibold text-foreground truncate">
            {activeMeta.label}
          </span>
          {activeProject && (
            <span className="text-[11px] text-muted truncate hidden sm:inline">
              · {activeProject.name}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            aria-label={`Información sobre ${activeMeta.infoName}`}
            title={`Información sobre ${activeMeta.infoName}`}
            onClick={() => onOpenTabInfo(activeTab)}
            className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
          >
            <Info className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <button
            type="button"
            aria-label="Cerrar panel derecho"
            title="Cerrar panel"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Selector horizontal de las 6 pestañas */}
      <nav
        role="tablist"
        aria-label="Pestañas operativas"
        className="shrink-0 flex items-center gap-1 overflow-x-auto scrollbar-thin border-b border-border-subtle px-2.5 py-2 bg-surface"
      >
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const selected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => onSelectTab(tab.id)}
              className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer shrink-0 ${
                selected
                  ? "bg-elevated text-foreground border border-border-strong"
                  : "text-muted hover:text-foreground hover:bg-elevated/60"
              }`}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{tab.label}</span>
              {tab.badge !== undefined && (
                <span
                  className={`rounded-full px-1.5 py-0.25 font-mono text-[10px] font-semibold ${
                    tab.badgeTone === "amber"
                      ? "bg-amber-500/20 text-amber-600 dark:text-amber-300"
                      : "bg-surface border border-border-subtle text-muted"
                  }`}
                >
                  {tab.badge}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Contenido de la pestaña */}
      <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-canvas/30">
        {!activeProject ? (
          <div className="p-6 text-xs text-muted">
            Seleccioná o creá un proyecto para ver el tablero operativo.
          </div>
        ) : (
          <>
            {activeTab === "pending" && (
              <div
                className={`flex-1 overflow-y-auto scrollbar-thin ${
                  compact
                    ? "p-3.5 space-y-5"
                    : "p-5 grid grid-cols-1 md:grid-cols-2 gap-5 items-start"
                }`}
              >
                <section className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-xs font-semibold uppercase tracking-wide text-secondary">
                      Requieren Intervención ({pendingHumanCount})
                    </h2>
                  </div>

                  {approvals.map((appr) => (
                    <div
                      key={appr.id}
                      className="rounded-2xl border border-amber-300/60 dark:border-amber-500/35 bg-surface p-3.5 space-y-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs font-semibold text-amber-800 dark:text-amber-300">
                          {appr.tool_name}.{appr.action_name}
                        </span>
                        <span className="font-mono text-[10px] uppercase text-amber-700 dark:text-amber-400">
                          {appr.risk_level}
                        </span>
                      </div>
                      <pre className="rounded-xl border border-border-subtle bg-elevated p-2 font-mono text-[11px] text-secondary overflow-x-auto">
                        {JSON.stringify(appr.redacted_args_json, null, 2)}
                      </pre>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => void onDecideApproval(appr, "approved")}
                          className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl bg-success py-1.5 text-xs font-semibold text-white hover:opacity-90 transition-opacity cursor-pointer"
                        >
                          <Check className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Aprobar</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void onDecideApproval(appr, "rejected")}
                          className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl border border-red-300 bg-red-50 dark:border-red-500/45 dark:bg-red-500/10 py-1.5 text-xs font-semibold text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer"
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Rechazar</span>
                        </button>
                      </div>
                    </div>
                  ))}

                  {humanInputTasks.map((t) => (
                    <div
                      key={t.id}
                      className="rounded-2xl border border-border-strong bg-surface p-3.5 space-y-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-foreground">
                          Input requerido: {t.title}
                        </span>
                        <span className="font-mono text-[10px] uppercase text-muted">
                          {t.priority}
                        </span>
                      </div>
                      <p className="text-xs text-secondary">
                        {t.question_prompt || t.description}
                      </p>
                      <div className="flex gap-2">
                        <input
                          aria-label={`Respuesta para ${t.title}`}
                          value={taskResponses[t.id] || ""}
                          onChange={(e) => onTaskResponseChange(t.id, e.target.value)}
                          placeholder="Tu respuesta para reanudar..."
                          className={`flex-1 min-w-0 ${inputBase}`}
                        />
                        <button
                          type="button"
                          onClick={() => void onRespondTask(t.id)}
                          className="rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer shrink-0"
                        >
                          Responder
                        </button>
                      </div>
                    </div>
                  ))}

                  {pendingHumanCount === 0 && (
                    <p className="rounded-xl border border-border-subtle bg-surface/60 px-3 py-2.5 text-xs text-muted">
                      No hay aprobaciones ni solicitudes pendientes.
                    </p>
                  )}
                </section>

                <section className="space-y-3">
                  <h2 className="text-xs font-semibold uppercase tracking-wide text-secondary">
                    Tareas del Proyecto ({tasks.length})
                  </h2>
                  <form onSubmit={onCreateTask} className="flex gap-2">
                    <input
                      aria-label="Título de nueva tarea"
                      value={newTaskTitle}
                      onChange={(e) => onNewTaskTitleChange(e.target.value)}
                      placeholder="Nueva tarea operativa..."
                      className={`flex-1 min-w-0 ${inputBase}`}
                    />
                    <button
                      type="submit"
                      className="rounded-xl border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                    >
                      Agregar
                    </button>
                  </form>
                  {tasks.length === 0 ? (
                    <p className="text-xs text-muted">Sin tareas registradas todavía.</p>
                  ) : (
                    <ul className="space-y-2">
                      {tasks.map((t) => (
                        <li
                          key={t.id}
                          className="min-w-0 rounded-xl border border-border-subtle bg-surface p-3 text-xs space-y-1"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="min-w-0 font-medium text-foreground break-words [overflow-wrap:anywhere]">
                              {t.title}
                            </span>
                            <span className="font-mono text-[10px] uppercase text-muted shrink-0">
                              {t.status}
                            </span>
                          </div>
                          {t.human_response && (
                            <p className="text-xs font-medium text-emerald-700 dark:text-emerald-300 break-words [overflow-wrap:anywhere]">
                              Respuesta: {t.human_response}
                            </p>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>
            )}

            {activeTab === "board" && (
              <div
                className={`flex-1 overflow-y-auto scrollbar-thin ${
                  compact ? "p-3.5 space-y-4" : "p-5 space-y-5"
                }`}
              >
                <form
                  onSubmit={onCreateNote}
                  className="rounded-2xl border border-border-subtle bg-surface p-3.5 space-y-2.5"
                >
                  <div className={`flex gap-2 ${compact ? "flex-col" : "flex-col sm:flex-row"}`}>
                    <select
                      aria-label="Tipo de nota"
                      value={noteKind}
                      onChange={(e) =>
                        onNoteKindChange(
                          e.target.value as "finding" | "decision" | "blocker" | "progress"
                        )
                      }
                      className={inputBase}
                    >
                      <option value="finding">Finding</option>
                      <option value="decision">Decision</option>
                      <option value="blocker">Blocker</option>
                      <option value="progress">Progress</option>
                    </select>
                    <input
                      aria-label="Título de la nota"
                      value={noteTitle}
                      onChange={(e) => onNoteTitleChange(e.target.value)}
                      placeholder="Título de la nota..."
                      className={`flex-1 ${inputBase}`}
                    />
                  </div>
                  <textarea
                    aria-label="Contenido de la nota"
                    value={noteContent}
                    onChange={(e) => onNoteContentChange(e.target.value)}
                    rows={compact ? 2 : 3}
                    placeholder="Hallazgo, decisión o bloqueo..."
                    className={`w-full ${inputBase}`}
                  />
                  <button
                    type="submit"
                    className="rounded-xl bg-accent px-4 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                  >
                    Publicar nota
                  </button>
                </form>

                <div className="flex flex-wrap items-center gap-1.5">
                  {["all", "finding", "decision", "blocker", "progress"].map((k) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => onNoteFilterChange(k)}
                      className={`rounded-full px-2.5 py-1 text-[11px] capitalize transition-colors cursor-pointer ${
                        noteFilter === k
                          ? "bg-elevated text-foreground font-semibold border border-border-strong"
                          : "text-muted hover:text-foreground hover:bg-surface"
                      }`}
                    >
                      {k}
                    </button>
                  ))}
                </div>

                {visibleNotes.length === 0 ? (
                  <p className="text-xs text-muted">No hay notas para mostrar.</p>
                ) : (
                  <div
                    className={`grid gap-3 ${
                      compact ? "grid-cols-1" : "grid-cols-1 md:grid-cols-2"
                    }`}
                  >
                    {visibleNotes.map((n) => (
                      <article
                        key={n.id}
                        className="min-w-0 overflow-hidden rounded-2xl border border-border-subtle bg-surface p-3.5 space-y-2"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <h3 className="min-w-0 text-xs font-semibold text-foreground break-words [overflow-wrap:anywhere]">
                            {n.title}
                          </h3>
                          <div className="flex items-center gap-1.5 shrink-0">
                            <span
                              className={`rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${
                                NOTE_KIND_BADGE[n.kind] || NOTE_KIND_BADGE.progress
                              }`}
                            >
                              {n.kind}
                            </span>
                            <button
                              type="button"
                              onClick={() => void onDeleteNote(n)}
                              title="Eliminar nota"
                              aria-label={`Eliminar nota ${n.title}`}
                              className="rounded-lg p-1 text-muted hover:text-red-500 hover:bg-red-500/10 transition-colors"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                        <p className="text-xs text-secondary whitespace-pre-wrap break-words [overflow-wrap:anywhere] leading-relaxed">
                          {n.content}
                        </p>
                      </article>
                    ))}
                  </div>
                )}
              </div>
            )}

            {activeTab === "memory" && (
              <AgentMemoryPanel
                projectId={activeProject.id}
                agents={agents}
                defaultAgentId={activeConv?.participant_agent_ids?.[0] ?? null}
                pendingMemory={pendingMemory}
                activeConversation={activeConv}
                compact={compact}
                onRefresh={onRefreshProject}
                onError={onError}
              />
            )}

            {activeTab === "activity" && (
              <ActivityPanel
                projectId={activeProject.id}
                metrics={metrics}
                activity={activity}
                agents={agents}
                compact={compact}
                onCancelRun={onCancelRun}
                onQueueChanged={onRefreshProject}
              />
            )}

            {activeTab === "files" && (
              <FilesPanel
                projectId={activeProject.id}
                compact={compact}
                onError={onError}
                onCountChange={setFilesCount}
              />
            )}

            {activeTab === "browser" && (
              <BrowserLivePanel
                projectId={activeProject.id}
                compact={compact}
                onError={onError}
              />
            )}

            {activeTab === "routines" && (
              <RoutinesPanel
                projectId={activeProject.id}
                agents={agents}
                compact={compact}
                onRefresh={onRefreshProject}
                onError={onError}
              />
            )}

            {activeTab === "voice" && (
              <VoiceCallPanel
                projectId={activeProject.id}
                conversations={conversations}
                agents={agents}
                compact={compact}
                onRefresh={onRefreshProject}
                onError={onError}
              />
            )}
          </>
        )}
      </div>
    </div>
  );

  return (
    <>
      <aside
        aria-label="Panel operativo derecho"
        style={{ width: `${width}px` }}
        className="relative hidden lg:flex flex-col min-h-0 shrink-0 border-l border-border-subtle bg-surface"
      >
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Redimensionar panel derecho"
          aria-valuemin={RIGHT_PANEL_MIN_WIDTH}
          aria-valuemax={RIGHT_PANEL_MAX_WIDTH}
          aria-valuenow={width}
          title="Arrastrá para cambiar el ancho del panel"
          onPointerDown={handleResizeStart}
          className={`absolute inset-y-0 -left-1 z-20 w-2 cursor-col-resize transition-colors ${
            isResizing ? "bg-accent/50" : "hover:bg-accent/30"
          }`}
        />
        {panelBody}
      </aside>

      <div
        data-dialog-overlay="true"
        className="fixed inset-0 z-40 lg:hidden flex justify-end bg-black/60"
        onClick={onClose}
      >
        <aside
          aria-label="Panel operativo móvil"
          onClick={(e) => e.stopPropagation()}
          className="w-[380px] max-w-[92vw] h-full border-l border-border-subtle bg-surface shadow-2xl"
        >
          {panelBody}
        </aside>
      </div>
    </>
  );
}
