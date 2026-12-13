"use client";

import { CheckCircle2, Clock, Filter, Loader2, RotateCcw, Search, StopCircle, XCircle, Zap } from "lucide-react";
import { useMemo, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { AgentQueuePanel } from "@/features/activity/AgentQueuePanel";
import { getAgentColor } from "@/lib/agentColors";
import { ActivityRunSummary, AgentProfile, ProjectMetrics } from "@/lib/api";

interface ActivityPanelProps {
  projectId?: string;
  metrics: ProjectMetrics | null;
  activity: ActivityRunSummary[];
  agents: AgentProfile[];
  compact?: boolean;
  onCancelRun: (runId: string) => Promise<void>;
  onQueueChanged?: () => void;
}

type DateRangeFilter = "all" | "1h" | "24h" | "7d" | "30d";

const selectClass =
  "w-full min-w-0 rounded-xl border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground focus:border-accent";

const CANCELLABLE_STATUSES = new Set([
  "queued",
  "running",
  "awaiting_approval",
  "awaiting_input",
  "awaiting_subrun",
]);

function matchesDateRange(createdAt: string, range: DateRangeFilter, fromDate: string): boolean {
  const ts = Date.parse(createdAt);
  if (Number.isNaN(ts)) return true;

  if (fromDate) {
    const startOfDay = Date.parse(`${fromDate}T00:00:00`);
    if (!Number.isNaN(startOfDay) && ts < startOfDay) {
      return false;
    }
  }

  if (range === "all") return true;
  const now = Date.now();
  const windowMs: Record<Exclude<DateRangeFilter, "all">, number> = {
    "1h": 60 * 60 * 1000,
    "24h": 24 * 60 * 60 * 1000,
    "7d": 7 * 24 * 60 * 60 * 1000,
    "30d": 30 * 24 * 60 * 60 * 1000,
  };
  return now - ts <= windowMs[range];
}

export function ActivityPanel({
  projectId,
  metrics,
  activity,
  agents,
  compact = false,
  onCancelRun,
  onQueueChanged,
}: ActivityPanelProps) {
  const [agentFilter, setAgentFilter] = useState<string>("all");
  const [toolFilter, setToolFilter] = useState<string>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [dateRange, setDateRange] = useState<DateRangeFilter>("all");
  const [fromDate, setFromDate] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");

  const agentsById = useMemo(
    () => Object.fromEntries(agents.map((a) => [a.id, a])),
    [agents]
  );

  const availableTools = useMemo(() => {
    const set = new Set<string>();
    for (const run of activity) {
      for (const te of run.tool_executions) {
        set.add(te.tool);
      }
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [activity]);

  const hasActiveFilters =
    agentFilter !== "all" ||
    toolFilter !== "all" ||
    statusFilter !== "all" ||
    dateRange !== "all" ||
    fromDate !== "" ||
    searchQuery.trim() !== "";

  const filteredActivity = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return activity.filter((run) => {
      if (agentFilter !== "all" && run.agent_id !== agentFilter) {
        return false;
      }

      if (toolFilter === "__with_tools__") {
        if (run.tool_executions.length === 0) return false;
      } else if (toolFilter === "__without_tools__") {
        if (run.tool_executions.length > 0) return false;
      } else if (toolFilter !== "all") {
        if (!run.tool_executions.some((te) => te.tool === toolFilter)) return false;
      }

      if (statusFilter === "errors_only") {
        const hasError =
          run.status === "failed" ||
          Boolean(run.error_message) ||
          run.tool_executions.some(
            (te) => te.status === "failed" || te.status === "permission_denied" || Boolean(te.error_message)
          );
        if (!hasError) return false;
      } else if (statusFilter !== "all" && run.status !== statusFilter) {
        return false;
      }

      if (!matchesDateRange(run.created_at, dateRange, fromDate)) {
        return false;
      }

      if (q) {
        const ag = agentsById[run.agent_id];
        const haystack = [
          ag?.slug ?? "",
          ag?.name ?? "",
          run.status,
          run.trigger_type,
          run.error_message ?? "",
          ...run.tool_executions.map((te) => `${te.tool} ${te.status} ${te.error_message ?? ""}`),
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }

      return true;
    });
  }, [activity, agentFilter, toolFilter, statusFilter, dateRange, fromDate, searchQuery, agentsById]);

  function resetFilters() {
    setAgentFilter("all");
    setToolFilter("all");
    setStatusFilter("all");
    setDateRange("all");
    setFromDate("");
    setSearchQuery("");
  }

  return (
    <div
      className={`flex-1 overflow-y-auto scrollbar-thin ${
        compact ? "p-3.5 space-y-4" : "p-4 sm:p-6 space-y-6"
      }`}
    >
      {metrics && (
        <div className="grid gap-2.5 grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))]">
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
              label: "Prompt Cache Hit",
              value:
                metrics.cache_hit_ratio !== undefined
                  ? `${Math.round(metrics.cache_hit_ratio * 100)}% (${metrics.total_cached_input_tokens ?? 0}t)`
                  : "—",
            },
            {
              label: "TTFT Promedio",
              value:
                metrics.avg_ttft_ms !== undefined && metrics.avg_ttft_ms !== null
                  ? `${Math.round(metrics.avg_ttft_ms)} ms`
                  : "—",
            },
            {
              label: "Duración Promedio",
              value: metrics.avg_duration_ms ? `${Math.round(metrics.avg_duration_ms)} ms` : "—",
            },
          ].map((card) => (
            <div
              key={card.label}
              className="min-w-0 rounded-2xl border border-border-subtle bg-surface p-3 shadow-xs"
            >
              <p className="text-[11px] text-muted leading-snug">{card.label}</p>
              <p className="mt-1 font-mono text-base font-semibold text-foreground break-words">
                {card.value}
              </p>
            </div>
          ))}
        </div>
      )}

      {projectId && (
        <AgentQueuePanel
          projectId={projectId}
          agents={agents}
          onQueueChanged={onQueueChanged}
        />
      )}

      {/* Barra de filtros */}
      <section
        aria-label="Filtros de actividad y tool calls"
        className="rounded-2xl border border-border-subtle bg-surface p-3.5 shadow-xs space-y-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
            <Filter className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
            <span>Filtros de Traza</span>
            <span className="font-mono font-normal text-muted">
              ({filteredActivity.length} de {activity.length})
            </span>
          </div>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-elevated px-2.5 py-1 text-xs font-medium text-secondary hover:text-accent transition-colors cursor-pointer"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              <span>Limpiar filtros</span>
            </button>
          )}
        </div>

        <div className="grid gap-2 grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))]">
          <select
            aria-label="Filtrar por agente"
            value={agentFilter}
            onChange={(e) => setAgentFilter(e.target.value)}
            className={selectClass}
          >
            <option value="all">Todos los agentes</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} (@{a.slug})
              </option>
            ))}
          </select>

          <select
            aria-label="Filtrar por tool"
            value={toolFilter}
            onChange={(e) => setToolFilter(e.target.value)}
            className={selectClass}
          >
            <option value="all">Todas las tools</option>
            <option value="__with_tools__">Solo con tool calls</option>
            <option value="__without_tools__">Sin tool calls</option>
            {availableTools.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>

          <select
            aria-label="Filtrar por estado"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className={selectClass}
          >
            <option value="all">Todos los estados</option>
            <option value="errors_only">Solo con errores / bloqueos</option>
            <option value="completed">completed</option>
            <option value="running">running</option>
            <option value="queued">queued</option>
            <option value="failed">failed</option>
            <option value="cancelled">cancelled</option>
            <option value="awaiting_approval">awaiting_approval</option>
            <option value="awaiting_input">awaiting_input</option>
            <option value="awaiting_subrun">awaiting_subrun</option>
          </select>

          <select
            aria-label="Filtrar por rango de tiempo"
            value={dateRange}
            onChange={(e) => setDateRange(e.target.value as DateRangeFilter)}
            className={selectClass}
          >
            <option value="all">Todo el tiempo</option>
            <option value="1h">Última hora</option>
            <option value="24h">Últimas 24 horas</option>
            <option value="7d">Últimos 7 días</option>
            <option value="30d">Últimos 30 días</option>
          </select>

          <input
            type="date"
            aria-label="Filtrar desde fecha"
            value={fromDate}
            onChange={(e) => setFromDate(e.target.value)}
            className={selectClass}
          />
        </div>

        <div className="relative">
          <Search
            className="h-3.5 w-3.5 text-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
            aria-hidden="true"
          />
          <input
            aria-label="Buscar en traza de ejecuciones"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Buscar por error, trigger, tool o agente..."
            className="w-full rounded-xl border border-border-strong bg-input pl-8 pr-3 py-1.5 text-xs text-foreground placeholder:text-muted focus:border-accent"
          />
        </div>
      </section>

      <div className="space-y-3">
        <h2 className="text-sm font-semibold text-foreground">
          Traza de Ejecuciones y Tool Calls
        </h2>
        {filteredActivity.length === 0 ? (
          <div className="rounded-2xl border border-border-subtle bg-surface p-6 text-center text-xs text-muted">
            {activity.length === 0
              ? "Todavía no hay ejecuciones registradas en este proyecto."
              : "Ninguna ejecución coincide con los filtros seleccionados."}
          </div>
        ) : (
          filteredActivity.map((r) => {
            const ag = agentsById[r.agent_id];
            const agColor = getAgentColor(ag?.slug || r.agent_id);
            const isRunning = r.status === "running";
            const hasRunningTool = r.tool_executions.some((te) => te.status === "running");
            const createdLabel = (() => {
              const d = new Date(r.created_at);
              return Number.isNaN(d.getTime()) ? "" : d.toLocaleString();
            })();
            return (
              <div
                key={r.id}
                className={`rounded-2xl border p-3.5 shadow-xs space-y-2 text-xs ${
                  isRunning
                    ? "border-accent/50 bg-accent/[0.03]"
                    : "border-border-subtle bg-surface"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <BotAvatar
                      slug={ag?.slug || r.agent_id}
                      name={ag?.name}
                      color={ag?.avatar_color}
                      shape={ag?.avatar_shape}
                      size="xs"
                    />
                    <span className={`font-mono font-semibold ${agColor.text}`}>
                      @{ag?.slug || r.agent_id.slice(0, 6)}
                    </span>
                    <span className="text-muted">{r.trigger_type}</span>
                    {r.fast_mode && (
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-600 dark:text-amber-300">
                        <Zap className="h-2.5 w-2.5" aria-hidden="true" />
                        Modo directo
                      </span>
                    )}
                    {r.parent_run_id && (
                      <span className="rounded-md bg-indigo-50 dark:bg-indigo-500/20 px-2 py-0.5 font-mono text-xs text-indigo-700 dark:text-indigo-300">
                        Delegada · depth {r.depth}
                      </span>
                    )}
                    {r.ttft_ms !== undefined && r.ttft_ms !== null && (
                      <span className="rounded-md bg-emerald-50 dark:bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[11px] text-emerald-700 dark:text-emerald-300">
                        TTFT {r.ttft_ms}ms
                      </span>
                    )}
                    {(r.cached_input_tokens ?? 0) > 0 && (
                      <span className="rounded-md bg-sky-50 dark:bg-sky-500/15 px-1.5 py-0.5 font-mono text-[11px] text-sky-700 dark:text-sky-300">
                        Cache {r.cached_input_tokens}t
                      </span>
                    )}
                    {createdLabel && (
                      <span className="font-mono text-[11px] text-muted">{createdLabel}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1.5 font-mono uppercase font-medium ${
                        isRunning ? "text-accent" : "text-foreground"
                      }`}
                    >
                      {isRunning && (
                        <span
                          className="h-2 w-2 rounded-full bg-accent animate-pulse"
                          aria-hidden="true"
                        />
                      )}
                      {r.status}
                      {isRunning && r.step_count > 0 ? ` · Paso ${r.step_count}` : ""}
                    </span>
                    {CANCELLABLE_STATUSES.has(r.status) && (
                      <button
                        type="button"
                        aria-label={`Cancelar corrida ${r.id}`}
                        onClick={() => void onCancelRun(r.id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/45 dark:bg-red-500/10 px-2 py-0.5 text-xs font-medium text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer"
                      >
                        <StopCircle className="h-3 w-3" aria-hidden="true" />
                        <span>Cancelar</span>
                      </button>
                    )}
                  </div>
                </div>
                {r.error_message && (
                  <p className="font-medium text-red-700 dark:text-red-300">
                    Error: {r.error_message}
                  </p>
                )}
                {(r.tool_executions.length > 0 || isRunning) && (
                  <ul className="space-y-1 border-t border-border-subtle pt-2">
                    {r.tool_executions.map((te) => {
                      const highlighted =
                        toolFilter !== "all" &&
                        toolFilter !== "__with_tools__" &&
                        toolFilter !== "__without_tools__" &&
                        te.tool === toolFilter;
                      const teRunning = te.status === "running";
                      const teOk = te.status === "succeeded";
                      const tePending = te.status === "pending_approval";
                      return (
                        <li
                          key={te.id}
                          className={`rounded-lg px-2 py-1 text-xs space-y-0.5 ${
                            teRunning
                              ? "bg-accent/10 border border-accent/35"
                              : highlighted
                                ? "bg-accent/10 border border-accent/30"
                                : ""
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 font-mono text-secondary min-w-0">
                              {teRunning ? (
                                <Loader2
                                  className="h-3 w-3 animate-spin text-accent shrink-0"
                                  aria-hidden="true"
                                />
                              ) : teOk ? (
                                <CheckCircle2
                                  className="h-3 w-3 text-emerald-500 shrink-0"
                                  aria-hidden="true"
                                />
                              ) : tePending ? (
                                <Clock
                                  className="h-3 w-3 text-amber-500 shrink-0"
                                  aria-hidden="true"
                                />
                              ) : (
                                <XCircle
                                  className="h-3 w-3 text-red-500 shrink-0"
                                  aria-hidden="true"
                                />
                              )}
                              <span className="truncate">
                                {te.tool} ({te.risk_level})
                              </span>
                            </span>
                            <span
                              className={`font-mono shrink-0 ${
                                teRunning ? "text-accent font-medium" : "text-muted"
                              }`}
                            >
                              {teRunning ? "En curso..." : te.status}
                              {te.duration_ms !== null ? ` · ${te.duration_ms}ms` : ""}
                            </span>
                          </div>
                          {te.args_preview && (
                            <p className="font-mono text-[11px] text-muted truncate pl-4.5">
                              {te.args_preview}
                            </p>
                          )}
                          {te.error_message && (
                            <p className="text-[11px] text-red-600 dark:text-red-300 pl-4.5">
                              {te.error_message}
                            </p>
                          )}
                        </li>
                      );
                    })}
                    {isRunning && !hasRunningTool && (
                      <li className="flex items-center gap-1.5 rounded-lg bg-elevated/70 px-2 py-1 text-[11px] font-mono text-muted">
                        <Loader2 className="h-3 w-3 animate-spin text-accent shrink-0" aria-hidden="true" />
                        <span>
                          Paso {r.step_count || 1} · Esperando respuesta del modelo...
                        </span>
                      </li>
                    )}
                  </ul>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
