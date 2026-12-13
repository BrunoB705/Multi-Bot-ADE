"use client";

import {
  AlertCircle,
  CheckCircle2,
  FileDiff,
  FlaskConical,
  History,
  Loader2,
  PanelRightClose,
  Play,
  RefreshCw,
  Send,
} from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import {
  apiFetch,
  CodingTaskDetail,
  CodingTaskDiff,
  CodingTaskRunTestsRequestBody,
  CodingTestPreset,
} from "@/lib/api";
import { CoderDiffTab } from "./CoderDiffTab";

export type CoderRightTab = "diff" | "tests" | "history";

function formatTestDuration(ms: number | null): string | null {
  if (ms == null || !Number.isFinite(ms)) return null;
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function getKindLabel(kind: string): string {
  if (kind === "initial") return "Inicial";
  if (kind === "redirect") return "Redirección";
  if (kind === "handoff") return "Posta";
  return kind;
}

function getTurnStatusLabel(status: string): { label: string; cls: string } {
  switch (status) {
    case "completed":
      return { label: "OK", cls: "text-emerald-600 dark:text-emerald-400" };
    case "running":
      return { label: "Corriendo", cls: "text-blue-600 dark:text-blue-400" };
    case "queued":
      return { label: "En cola", cls: "text-indigo-500" };
    case "cancelled":
      return { label: "Detenido", cls: "text-amber-600 dark:text-amber-400" };
    case "failed":
      return { label: "Falló", cls: "text-danger" };
    default:
      return { label: status, cls: "text-muted" };
  }
}

interface CoderDiffAndTestsPanelProps {
  projectId: string;
  task: CodingTaskDetail | null;
  diff: CodingTaskDiff | null;
  loadingDiff: boolean;
  activeTab: CoderRightTab;
  onTabChange: (tab: CoderRightTab) => void;
  onRefreshDiff: () => Promise<void>;
  runningTests: boolean;
  onRunTests: (body: CodingTaskRunTestsRequestBody) => Promise<void>;
  onSendTestFailureToAgent: () => Promise<void>;
  sendingFailure: boolean;
  onCollapse?: () => void;
}

export function CoderDiffAndTestsPanel({
  projectId,
  task,
  diff,
  loadingDiff,
  activeTab,
  onTabChange,
  onRefreshDiff,
  runningTests,
  onRunTests,
  onSendTestFailureToAgent,
  sendingFailure,
  onCollapse,
}: CoderDiffAndTestsPanelProps) {
  const [testCmdInput, setTestCmdInput] = useState("");
  const [saveAsRepoDefault, setSaveAsRepoDefault] = useState(false);
  const [testPresets, setTestPresets] = useState<CodingTestPreset[]>([]);
  const [loadingPresets, setLoadingPresets] = useState(false);

  const taskId = task?.id ?? null;
  const taskTestCmd = task?.test_command ?? "";

  useEffect(() => {
    setTestCmdInput(taskTestCmd);
    setSaveAsRepoDefault(false);
  }, [taskId, taskTestCmd]);

  useEffect(() => {
    if (!taskId || activeTab !== "tests") return;
    let cancelled = false;
    setLoadingPresets(true);
    void apiFetch<CodingTestPreset[]>(
      `/api/v1/projects/${projectId}/coder/tasks/${taskId}/test-presets`
    )
      .then((list) => {
        if (!cancelled) setTestPresets(list);
      })
      .catch(() => {
        if (!cancelled) setTestPresets([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingPresets(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, taskId, activeTab]);

  const filesCount = diff?.files_changed.length ?? task?.files_changed.length ?? 0;

  async function handleRunTestsSubmit(e: FormEvent) {
    e.preventDefault();
    if (!task || task.status === "discarded" || task.status === "preparing") return;
    await onRunTests({
      command: testCmdInput.trim() || null,
      save_as_repo_default: saveAsRepoDefault,
    });
  }

  return (
    <aside className="flex h-full w-full flex-col border-t border-border-subtle bg-surface/75 lg:w-96 xl:w-[420px] lg:shrink-0 lg:border-t-0 lg:border-l">
      <div className="flex items-center justify-between gap-2 border-b border-border-subtle px-3 py-2">
        <div role="tablist" aria-label="Inspector de código" className="flex items-center gap-1">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "diff"}
            onClick={() => onTabChange("diff")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors cursor-pointer ${
              activeTab === "diff"
                ? "bg-accent/15 text-accent"
                : "text-muted hover:text-foreground hover:bg-elevated"
            }`}
          >
            <FileDiff className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Diff{filesCount > 0 ? ` (${filesCount})` : ""}</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "tests"}
            onClick={() => onTabChange("tests")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors cursor-pointer ${
              activeTab === "tests"
                ? "bg-accent/15 text-accent"
                : "text-muted hover:text-foreground hover:bg-elevated"
            }`}
          >
            <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Tests</span>
            {task?.last_test_status === "passed" && (
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-label="Tests OK" />
            )}
            {task?.last_test_status === "failed" && (
              <span className="h-1.5 w-1.5 rounded-full bg-danger" aria-label="Tests fallaron" />
            )}
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "history"}
            onClick={() => onTabChange("history")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors cursor-pointer ${
              activeTab === "history"
                ? "bg-accent/15 text-accent"
                : "text-muted hover:text-foreground hover:bg-elevated"
            }`}
          >
            <History className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Historial</span>
          </button>
        </div>

        <div className="flex items-center gap-1">
          {activeTab === "diff" && task && (
            <button
              type="button"
              disabled={loadingDiff}
              onClick={() => void onRefreshDiff()}
              title="Actualizar diff"
              aria-label="Actualizar diff"
              className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated disabled:opacity-40 cursor-pointer"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loadingDiff ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
            </button>
          )}
          {onCollapse && (
            <button
              type="button"
              onClick={onCollapse}
              title="Ocultar panel derecho"
              aria-label="Ocultar panel derecho"
              className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
            >
              <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>

      {!task ? (
        <div className="flex flex-1 items-center justify-center p-5 text-center text-xs text-muted">
          Seleccioná una tarea para inspeccionar su diff, correr tests o revisar el historial de
          turnos.
        </div>
      ) : activeTab === "diff" ? (
        <CoderDiffTab
          task={task}
          diff={diff}
          onOpenTestsTab={() => onTabChange("tests")}
        />
      ) : activeTab === "tests" ? (
        <div className="flex flex-1 min-h-0 flex-col p-3 gap-3 overflow-hidden">
          <form onSubmit={handleRunTestsSubmit} className="space-y-2 shrink-0">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="coder-test-cmd" className="block text-[11px] font-medium text-secondary">
                Comando de tests (corre dentro del sandbox)
              </label>
              {loadingPresets && (
                <span className="text-[10px] text-muted">Detectando tests…</span>
              )}
            </div>
            {testPresets.length > 0 && (
              <select
                aria-label="Seleccionar test del repositorio"
                value={testPresets.some((p) => p.command === testCmdInput) ? testCmdInput : ""}
                disabled={
                  task.status === "discarded" || task.status === "preparing" || runningTests
                }
                onChange={(e) => {
                  if (e.target.value) setTestCmdInput(e.target.value);
                }}
                className="w-full rounded-xl border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground focus:border-accent disabled:opacity-50"
              >
                <option value="">Elegir test o suite del repositorio…</option>
                {testPresets.some((p) => p.kind === "suite") && (
                  <optgroup label="Suites y chequeos del proyecto">
                    {testPresets
                      .filter((p) => p.kind === "suite")
                      .map((p) => (
                        <option key={p.id} value={p.command}>
                          {p.label}
                        </option>
                      ))}
                  </optgroup>
                )}
                {testPresets.some((p) => p.kind === "file") && (
                  <optgroup label="Archivos de test individuales">
                    {testPresets
                      .filter((p) => p.kind === "file")
                      .map((p) => (
                        <option key={p.id} value={p.command}>
                          {p.label}
                        </option>
                      ))}
                  </optgroup>
                )}
              </select>
            )}
            <div className="flex items-center gap-1.5">
              <input
                id="coder-test-cmd"
                disabled={
                  task.status === "discarded" || task.status === "preparing" || runningTests
                }
                value={testCmdInput}
                onChange={(e) => setTestCmdInput(e.target.value)}
                placeholder="Ej. uv run pytest o pnpm test"
                className="flex-1 rounded-xl border border-border-strong bg-input px-2.5 py-1.5 font-mono text-xs text-foreground placeholder:text-muted focus:border-accent disabled:opacity-50"
              />
              <button
                type="submit"
                disabled={
                  task.status === "discarded" || task.status === "preparing" || runningTests
                }
                className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-45 cursor-pointer"
              >
                {runningTests || task.last_test_status === "running" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>Ejecutar</span>
              </button>
            </div>
            <label className="inline-flex items-center gap-2 text-[11px] text-secondary cursor-pointer select-none">
              <input
                type="checkbox"
                checked={saveAsRepoDefault}
                onChange={(e) => setSaveAsRepoDefault(e.target.checked)}
                disabled={
                  task.status === "discarded" || task.status === "preparing" || runningTests
                }
                className="rounded border-border-strong accent-accent"
              />
              <span>Guardar por defecto para este repo</span>
            </label>
          </form>

          {task.last_test_status !== "none" && (
            <div className="flex flex-wrap items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-1.5 text-xs font-semibold">
                {task.last_test_status === "passed" ? (
                  <>
                    <CheckCircle2 className="h-4 w-4 text-emerald-500" aria-hidden="true" />
                    <span className="text-emerald-600 dark:text-emerald-400">Tests aprobados</span>
                  </>
                ) : task.last_test_status === "failed" ? (
                  <>
                    <AlertCircle className="h-4 w-4 text-danger" aria-hidden="true" />
                    <span className="text-danger">Tests fallaron</span>
                  </>
                ) : (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden="true" />
                    <span className="text-accent">Ejecutando tests…</span>
                  </>
                )}
                {formatTestDuration(task.last_test_duration_ms) && (
                  <span className="text-[11px] font-normal text-muted">
                    ({formatTestDuration(task.last_test_duration_ms)})
                  </span>
                )}
              </div>

              {task.last_test_status === "failed" &&
                task.status !== "discarded" &&
                task.status !== "preparing" && (
                <button
                  type="button"
                  disabled={sendingFailure}
                  onClick={() => void onSendTestFailureToAgent()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-danger/45 bg-danger/15 px-2.5 py-1 text-[11px] font-semibold text-danger hover:bg-danger/25 disabled:opacity-50 cursor-pointer"
                >
                  {sendingFailure ? (
                    <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                  ) : (
                    <Send className="h-3 w-3" aria-hidden="true" />
                  )}
                  <span>Enviar fallo al agente</span>
                </button>
              )}
            </div>
          )}

          <div className="flex-1 min-h-0 overflow-auto scrollbar-thin rounded-xl border border-border-subtle bg-elevated/90 p-3">
            {task.last_test_output ? (
              <pre className="font-mono text-[11px] leading-relaxed text-foreground whitespace-pre-wrap break-words">
                {task.last_test_output}
              </pre>
            ) : (
              <p className="text-xs text-muted">
                Todavía no hay salida de tests. Presioná <strong>Ejecutar</strong> para correr la
                suite en el sandbox aislado.
              </p>
            )}
          </div>
        </div>
      ) : (
        <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-3">
          {task.turns.length === 0 ? (
            <p className="text-xs text-muted text-center py-6">
              Todavía no se registraron turnos para esta tarea.
            </p>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-border-subtle">
              <table className="w-full text-left text-[11px] border-collapse">
                <thead className="bg-elevated text-[10px] uppercase tracking-wider text-muted border-b border-border-subtle">
                  <tr>
                    <th className="px-2.5 py-2">#</th>
                    <th className="px-2.5 py-2">Agente</th>
                    <th className="px-2.5 py-2">Modelo</th>
                    <th className="px-2.5 py-2">Tipo</th>
                    <th className="px-2.5 py-2">Estado</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {task.turns.map((turn) => {
                    const st = getTurnStatusLabel(turn.status);
                    return (
                      <tr key={turn.id} className="align-top hover:bg-elevated/40">
                        <td className="px-2.5 py-2 font-mono text-muted">{turn.turn_index}</td>
                        <td className="px-2.5 py-2">
                          <div className="flex items-center gap-1.5">
                            <BotAvatar
                              slug={turn.agent_slug ?? "coder"}
                              name={turn.agent_name ?? undefined}
                              color={turn.agent_avatar_color}
                              size="xs"
                            />
                            <span className="font-medium text-foreground">
                              @{turn.agent_slug ?? "agente"}
                            </span>
                          </div>
                          {(turn.summary_text || turn.prompt) && (
                            <p className="mt-1 text-[10px] text-muted line-clamp-2 max-w-[180px]">
                              {turn.summary_text || turn.prompt}
                            </p>
                          )}
                        </td>
                        <td className="px-2.5 py-2 font-mono text-[10px] text-secondary">
                          <div className="truncate max-w-[110px]" title={turn.model_id ?? ""}>
                            {turn.model_id || "—"}
                          </div>
                          {turn.reasoning_effort && (
                            <div className="text-muted">{turn.reasoning_effort}</div>
                          )}
                        </td>
                        <td className="px-2.5 py-2 text-secondary">{getKindLabel(turn.kind)}</td>
                        <td className={`px-2.5 py-2 font-semibold ${st.cls}`}>{st.label}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
