"use client";

import {
  AlertCircle,
  CheckCircle2,
  Clock,
  FileCode2,
  FlaskConical,
  GitBranch,
  Loader2,
  Trash2,
} from "lucide-react";
import {
  CSSProperties,
  PointerEvent as ReactPointerEvent,
  useEffect,
  useMemo,
  useState,
} from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { CodingTaskItem, CodingTaskStatus } from "@/lib/api";

export type CoderSidebarFilter = "active" | "published" | "all";

export const CODER_SIDEBAR_MIN_WIDTH = 240;
export const CODER_SIDEBAR_MAX_WIDTH = 560;
export const CODER_SIDEBAR_DEFAULT_WIDTH = 288;

const LIVE_TICK_STATUSES: ReadonlySet<CodingTaskStatus> = new Set([
  "preparing",
  "running",
  "in_qa",
]);

export function isTaskActiveStatus(status: CodingTaskStatus): boolean {
  return (
    status === "preparing" ||
    status === "queued" ||
    status === "running" ||
    status === "in_qa"
  );
}

export function formatElapsedSeconds(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  if (hours > 0) return `${hours}h ${mins}m`;
  if (mins > 0) return `${mins}m ${secs.toString().padStart(2, "0")}s`;
  return `${secs}s`;
}

export function getStatusMeta(status: CodingTaskStatus): {
  label: string;
  badgeClass: string;
  cardTintClass: string;
} {
  switch (status) {
    case "preparing":
      return {
        label: "Preparando",
        badgeClass: "bg-sky-500/15 text-sky-600 dark:text-sky-400 border-sky-500/35",
        cardTintClass: "border-sky-500/35 bg-sky-500/5",
      };
    case "queued":
      return {
        label: "En cola",
        badgeClass: "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400 border-indigo-500/35",
        cardTintClass: "border-indigo-500/30 bg-indigo-500/5",
      };
    case "running":
      return {
        label: "Corriendo",
        badgeClass: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/35",
        cardTintClass: "border-blue-500/40 bg-blue-500/8",
      };
    case "in_qa":
      return {
        label: "En QA",
        badgeClass: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/35",
        cardTintClass: "border-amber-500/40 bg-amber-500/8",
      };
    case "ready_for_review":
      return {
        label: "Revisar",
        badgeClass: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/35",
        cardTintClass: "border-emerald-500/35 bg-emerald-500/6",
      };
    case "branch_published":
      return {
        label: "Publicada",
        badgeClass: "bg-teal-500/15 text-teal-600 dark:text-teal-400 border-teal-500/35",
        cardTintClass: "border-teal-500/30 bg-teal-500/5",
      };
    case "failed":
      return {
        label: "Error",
        badgeClass: "bg-red-500/15 text-red-600 dark:text-red-400 border-red-500/35",
        cardTintClass: "border-red-500/35 bg-red-500/6",
      };
    case "discarded":
      return {
        label: "Descartada",
        badgeClass: "bg-elevated text-muted border-border-strong",
        cardTintClass: "border-border-subtle bg-elevated/40 opacity-70",
      };
  }
}

interface CoderTasksSidebarProps {
  tasks: CodingTaskItem[];
  selectedTaskId: string | null;
  onSelectTask: (taskId: string) => void;
  filter: CoderSidebarFilter;
  onFilterChange: (next: CoderSidebarFilter) => void;
  loading: boolean;
  width: number;
  onWidthChange: (nextWidth: number) => void;
}

export function CoderTasksSidebar({
  tasks,
  selectedTaskId,
  onSelectTask,
  filter,
  onFilterChange,
  loading,
  width,
  onWidthChange,
}: CoderTasksSidebarProps) {
  const hasTickingTask = useMemo(
    () => tasks.some((t) => LIVE_TICK_STATUSES.has(t.status)),
    [tasks]
  );

  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [isResizing, setIsResizing] = useState(false);

  function handleResizeStart(e: ReactPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = width;
    setIsResizing(true);
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const maxAllowed = Math.min(
      CODER_SIDEBAR_MAX_WIDTH,
      Math.max(CODER_SIDEBAR_MIN_WIDTH, window.innerWidth - 420)
    );

    const onPointerMove = (ev: PointerEvent) => {
      const next = Math.round(
        Math.min(
          maxAllowed,
          Math.max(CODER_SIDEBAR_MIN_WIDTH, startWidth + (ev.clientX - startX))
        )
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

  useEffect(() => {
    if (!hasTickingTask) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [hasTickingTask]);

  const filteredTasks = useMemo(() => {
    if (filter === "active") {
      return tasks.filter(
        (t) => t.status !== "branch_published" && t.status !== "discarded"
      );
    }
    if (filter === "published") {
      return tasks.filter((t) => t.status === "branch_published");
    }
    return tasks;
  }, [tasks, filter]);

  const counts = useMemo(() => {
    let active = 0;
    let published = 0;
    for (const t of tasks) {
      if (t.status === "branch_published") published += 1;
      else if (t.status !== "discarded") active += 1;
    }
    return { active, published, all: tasks.length };
  }, [tasks]);

  return (
    <aside
      aria-label="Tareas en paralelo"
      style={{ "--coder-sidebar-width": `${width}px` } as CSSProperties}
      className="relative flex h-full w-full flex-col border-b border-border-subtle bg-surface/70 lg:w-[var(--coder-sidebar-width)] lg:shrink-0 lg:border-b-0 lg:border-r"
    >
      <div className="border-b border-border-subtle px-3 py-2.5 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">
            Tareas en paralelo
          </span>
          {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted" aria-hidden="true" />}
        </div>

        <div
          role="tablist"
          aria-label="Filtrar tareas de código"
          className="grid grid-cols-3 gap-1 rounded-xl border border-border-subtle bg-elevated p-0.5"
        >
          {(
            [
              { id: "active", label: "Activas", count: counts.active },
              { id: "published", label: "Publicadas", count: counts.published },
              { id: "all", label: "Todas", count: counts.all },
            ] as const
          ).map((tab) => {
            const active = filter === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onFilterChange(tab.id)}
                className={`rounded-lg px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer truncate ${
                  active
                    ? "bg-surface text-foreground shadow-xs"
                    : "text-muted hover:text-foreground"
                }`}
              >
                {tab.label} ({tab.count})
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto scrollbar-thin p-2.5 space-y-2">
        {filteredTasks.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border-strong bg-elevated/40 p-4 text-center space-y-1">
            <p className="text-xs font-medium text-secondary">
              {filter === "active"
                ? "No hay tareas activas"
                : filter === "published"
                  ? "Todavía no publicaste ramas"
                  : "Sin tareas en este repositorio"}
            </p>
            <p className="text-[11px] text-muted">
              Hacé clic en <strong>+ Nueva tarea</strong> para lanzar un agente en su propio sandbox.
            </p>
          </div>
        ) : (
          filteredTasks.map((task) => {
            const selected = task.id === selectedTaskId;
            const meta = getStatusMeta(task.status);
            const isTicking = LIVE_TICK_STATUSES.has(task.status);
            const startedMs = Date.parse(task.updated_at || task.created_at);
            const elapsedSec = Number.isFinite(startedMs)
              ? Math.max(0, Math.floor((nowMs - startedMs) / 1000))
              : 0;

            const stepPreview =
              task.last_step_label ||
              (task.status === "preparing"
                ? "Preparando clon y dependencias…"
                : task.status === "queued"
                  ? "Esperando turno en el worker…"
                  : task.status === "ready_for_review"
                    ? "Listo para revisar cambios"
                    : task.status === "branch_published"
                      ? `Rama publicada: ${task.published_branch_name || task.branch_name}`
                      : task.status === "failed"
                        ? task.error_message || "Falló la ejecución"
                        : task.status === "discarded"
                          ? "Sandbox descartado"
                          : "En ejecución…");

            return (
              <button
                key={task.id}
                type="button"
                onClick={() => onSelectTask(task.id)}
                className={`w-full text-left rounded-xl border p-2.5 transition-all cursor-pointer space-y-1.5 ${
                  selected
                    ? "border-accent bg-accent/10 ring-1 ring-accent/40 shadow-xs"
                    : `${meta.cardTintClass} hover:border-border-strong`
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-xs font-semibold text-foreground line-clamp-2 leading-snug">
                    {task.title}
                  </span>
                  <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${meta.badgeClass}`}
                  >
                    {isTicking ? (
                      <>
                        <span className="h-1.5 w-1.5 rounded-full bg-current animate-pulse" />
                        <span className="font-mono tabular-nums">
                          {formatElapsedSeconds(elapsedSec)}
                        </span>
                      </>
                    ) : task.status === "ready_for_review" || task.status === "branch_published" ? (
                      <>
                        <CheckCircle2 className="h-2.5 w-2.5" aria-hidden="true" />
                        <span>{meta.label}</span>
                      </>
                    ) : task.status === "failed" ? (
                      <>
                        <AlertCircle className="h-2.5 w-2.5" aria-hidden="true" />
                        <span>{meta.label}</span>
                      </>
                    ) : task.status === "discarded" ? (
                      <>
                        <Trash2 className="h-2.5 w-2.5" aria-hidden="true" />
                        <span>{meta.label}</span>
                      </>
                    ) : (
                      <>
                        <Clock className="h-2.5 w-2.5" aria-hidden="true" />
                        <span>{meta.label}</span>
                      </>
                    )}
                  </span>
                </div>

                <div className="flex items-center gap-1.5 min-w-0">
                  <BotAvatar
                    slug={task.current_agent_slug ?? "coder"}
                    name={task.current_agent_name ?? undefined}
                    color={task.current_agent_avatar_color}
                    status={isTicking ? "working" : undefined}
                    size="xs"
                  />
                  <span className="text-[11px] font-medium text-secondary shrink-0">
                    @{task.current_agent_slug ?? "agente"}
                  </span>
                  <span className="text-[11px] text-muted truncate">· {stepPreview}</span>
                </div>

                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px] text-muted">
                  <span
                    className="inline-flex items-center gap-1 font-mono truncate max-w-[140px]"
                    title={`${task.repo_name} · ${task.branch_name}`}
                  >
                    <GitBranch className="h-3 w-3 shrink-0" aria-hidden="true" />
                    <span className="truncate">{task.branch_name}</span>
                  </span>

                  {task.files_changed.length > 0 && (
                    <span className="inline-flex items-center gap-0.5">
                      <FileCode2 className="h-3 w-3 shrink-0" aria-hidden="true" />
                      <span>
                        {task.files_changed.length}{" "}
                        {task.files_changed.length === 1 ? "archivo" : "archivos"}
                      </span>
                    </span>
                  )}

                  {task.last_test_status === "passed" && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 px-1.5 py-0.5 font-medium text-emerald-600 dark:text-emerald-400">
                      <FlaskConical className="h-2.5 w-2.5" aria-hidden="true" />
                      tests OK
                    </span>
                  )}
                  {task.last_test_status === "failed" && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-red-500/15 px-1.5 py-0.5 font-medium text-red-600 dark:text-red-400">
                      <FlaskConical className="h-2.5 w-2.5" aria-hidden="true" />
                      tests falló
                    </span>
                  )}
                  {task.last_test_status === "running" && (
                    <span className="inline-flex items-center gap-0.5 rounded bg-blue-500/15 px-1.5 py-0.5 font-medium text-blue-600 dark:text-blue-400">
                      <Loader2 className="h-2.5 w-2.5 animate-spin" aria-hidden="true" />
                      tests…
                    </span>
                  )}
                </div>
              </button>
            );
          })
        )}
      </div>

      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Redimensionar panel de tareas en paralelo"
        aria-valuemin={CODER_SIDEBAR_MIN_WIDTH}
        aria-valuemax={CODER_SIDEBAR_MAX_WIDTH}
        aria-valuenow={width}
        tabIndex={0}
        title="Arrastrá para cambiar el ancho de las tareas en paralelo"
        onPointerDown={handleResizeStart}
        onKeyDown={(e) => {
          if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
          e.preventDefault();
          const delta = e.key === "ArrowRight" ? 16 : -16;
          onWidthChange(
            Math.min(
              CODER_SIDEBAR_MAX_WIDTH,
              Math.max(CODER_SIDEBAR_MIN_WIDTH, width + delta)
            )
          );
        }}
        className={`absolute inset-y-0 -right-1 z-20 hidden w-2 cursor-col-resize transition-colors lg:block ${
          isResizing ? "bg-accent/50" : "hover:bg-accent/30 focus-visible:bg-accent/40"
        }`}
      />
    </aside>
  );
}
