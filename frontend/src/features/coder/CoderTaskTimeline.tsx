"use client";

import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CornerDownLeft,
  GitBranch,
  Loader2,
  Play,
  Plus,
  Square,
  Terminal,
  Trash2,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import {
  CODER_VARIANTS,
  CodingTaskDetail,
  CodingTaskRedirectRequestBody,
  CodingTaskStep,
  ProviderItem,
  ProviderModelItem,
} from "@/lib/api";
import { VARIANT_LABELS } from "./coderModalShared";
import { getStatusMeta, isTaskActiveStatus } from "./CoderTasksSidebar";
import { CoderTurnCard } from "./CoderTurnCard";

interface CoderTaskTimelineProps {
  task: CodingTaskDetail | null;
  liveBootstrapSteps: CodingTaskStep[];
  liveStreamByTurn: Record<string, string>;
  cliProviders: ProviderItem[];
  modelsByProvider: Record<string, ProviderModelItem[]>;
  onFetchProviderModels: (providerId: string, force?: boolean) => void;
  busyAction: string | null;
  onStop: () => Promise<void>;
  onRedirect: (body: CodingTaskRedirectRequestBody) => Promise<boolean>;
  onOpenHandoff: () => void;
  onRunTestsQuick: () => Promise<void>;
  onOpenPublish: () => void;
  onDiscard: () => Promise<void>;
  onCreateNewTask: () => void;
}

export function CoderTaskTimeline({
  task,
  liveBootstrapSteps,
  liveStreamByTurn,
  cliProviders,
  modelsByProvider,
  onFetchProviderModels,
  busyAction,
  onStop,
  onRedirect,
  onOpenHandoff,
  onRunTestsQuick,
  onOpenPublish,
  onDiscard,
  onCreateNewTask,
}: CoderTaskTimelineProps) {
  const [instruction, setInstruction] = useState("");
  const [modelId, setModelId] = useState("");
  const [variant, setVariant] = useState("default");
  const [showBootstrapLog, setShowBootstrapLog] = useState(false);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);

  const taskId = task?.id ?? null;
  const taskProviderId = task?.provider_connection_id ?? "";
  const taskModelId = task?.model_id ?? "";
  const taskEffort = task?.reasoning_effort ?? "default";

  useEffect(() => {
    setInstruction("");
    setShowBootstrapLog(false);
  }, [taskId]);

  useEffect(() => {
    setModelId(taskModelId);
    setVariant(taskEffort || "default");
    if (taskProviderId) {
      onFetchProviderModels(taskProviderId);
    }
  }, [taskId, taskProviderId, taskModelId, taskEffort, onFetchProviderModels]);

  const lastTurn = task?.turns[task.turns.length - 1];
  const liveStepCount =
    liveBootstrapSteps.length +
    (task?.turns.reduce((acc, t) => acc + t.steps.length, 0) ?? 0);
  const liveDeltaLen = Object.values(liveStreamByTurn).reduce((acc, txt) => acc + txt.length, 0);

  useEffect(() => {
    timelineEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [taskId, liveStepCount, liveDeltaLen, lastTurn?.status]);

  if (!task) {
    return (
      <section className="flex flex-1 min-w-0 flex-col items-center justify-center p-6 text-center bg-canvas/40">
        <div className="max-w-sm space-y-3">
          <div className="mx-auto inline-flex h-12 w-12 items-center justify-center rounded-2xl border border-border-strong bg-surface text-accent shadow-xs">
            <Terminal className="h-6 w-6" aria-hidden="true" />
          </div>
          <h3 className="text-sm font-semibold text-foreground">
            Seleccioná una tarea o lanzá una nueva
          </h3>
          <p className="text-xs text-muted leading-relaxed">
            Acá vas a ver en vivo cada archivo leído, búsqueda, edición y comando ejecutado por el
            agente, además de frenar y redirigir o pasar la posta a otro rol.
          </p>
          <button
            type="button"
            onClick={onCreateNewTask}
            className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Nueva tarea</span>
          </button>
        </div>
      </section>
    );
  }

  const isActive = isTaskActiveStatus(task.status);
  const isDiscarded = task.status === "discarded";
  const isPreparing = task.status === "preparing";
  const sandboxUnavailable = isDiscarded || isPreparing;
  const statusMeta = getStatusMeta(task.status);
  const providerObj = cliProviders.find((p) => p.id === task.provider_connection_id);
  const providerModels = task.provider_connection_id
    ? modelsByProvider[task.provider_connection_id] ?? []
    : [];
  const hasModelInList = providerModels.some((m) => m.id === modelId);

  async function handleSubmitRedirect(e: FormEvent) {
    e.preventDefault();
    const clean = instruction.trim();
    if (!clean || sandboxUnavailable) return;
    const ok = await onRedirect({
      instruction: clean,
      model_id: modelId.trim() || null,
      reasoning_effort: variant || "default",
      provider_connection_id: task?.provider_connection_id ?? null,
    });
    if (ok) {
      setInstruction("");
    }
  }

  return (
    <section className="flex flex-1 min-w-0 flex-col bg-canvas/30">
      <header className="border-b border-border-subtle bg-surface/80 px-4 py-3 space-y-2">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-foreground truncate">{task.title}</h2>
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${statusMeta.badgeClass}`}
              >
                {isActive && <span className="h-1.5 w-1.5 rounded-full bg-current animate-pulse" />}
                <span>{statusMeta.label}</span>
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-secondary">
              <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                <BotAvatar
                  slug={task.current_agent_slug ?? "coder"}
                  name={task.current_agent_name ?? undefined}
                  color={task.current_agent_avatar_color}
                  status={isActive ? "working" : undefined}
                  size="xs"
                />
                <span>@{task.current_agent_slug ?? "agente"}</span>
              </span>

              <span className="text-muted">·</span>

              <span className="inline-flex items-center gap-1 rounded-md border border-border-subtle bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-secondary">
                {providerObj ? `${providerObj.name} · ` : ""}
                {task.model_id || "modelo por defecto"}
              </span>

              <span className="inline-flex items-center rounded-md border border-border-subtle bg-elevated px-1.5 py-0.5 text-[10px] text-muted">
                esfuerzo:{" "}
                {VARIANT_LABELS[task.reasoning_effort || "default"] ?? task.reasoning_effort}
              </span>

              <span className="inline-flex items-center gap-1 font-mono text-[10px] text-muted">
                <GitBranch className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>{task.branch_name}</span>
                <span className="opacity-70">← {task.base_branch}</span>
              </span>
            </div>
          </div>

          {isActive && (
            <button
              type="button"
              disabled={busyAction === "stop"}
              onClick={() => void onStop()}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-red-500/45 bg-red-500/15 px-3 py-1.5 text-xs font-semibold text-red-600 dark:text-red-300 hover:bg-red-500/25 disabled:opacity-50 cursor-pointer"
            >
              {busyAction === "stop" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Square className="h-3 w-3 fill-current" aria-hidden="true" />
              )}
              <span>Frenar</span>
            </button>
          )}
        </div>
      </header>

      <div className="flex-1 overflow-y-auto scrollbar-thin px-4 py-3 space-y-4">
        {task.published_branch_name && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3 py-2 text-xs">
            <div className="flex items-center gap-2 text-emerald-700 dark:text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>
                Rama publicada en tu repo local:{" "}
                <code className="font-mono font-semibold">{task.published_branch_name}</code>
              </span>
            </div>
            <span className="text-[10px] text-muted hidden sm:inline">
              Podés seguir iterando o republicar
            </span>
          </div>
        )}

        {task.error_message && (
          <div className="flex items-start gap-2 rounded-xl border border-danger/45 bg-danger/10 px-3 py-2.5 text-xs text-danger">
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <div className="min-w-0 break-words">{task.error_message}</div>
          </div>
        )}

        {(task.status === "preparing" ||
          liveBootstrapSteps.length > 0 ||
          task.bootstrap_log) && (
          <div className="rounded-xl border border-border-subtle bg-surface/90 p-3 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-medium text-foreground">
                {task.status === "preparing" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-500" aria-hidden="true" />
                ) : (
                  <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
                )}
                <span>Preparación del sandbox ({task.repo_name})</span>
              </div>
              {task.bootstrap_log && (
                <button
                  type="button"
                  onClick={() => setShowBootstrapLog((v) => !v)}
                  className="inline-flex items-center gap-1 text-[11px] text-muted hover:text-foreground cursor-pointer"
                >
                  {showBootstrapLog ? (
                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>{showBootstrapLog ? "Ocultar log" : "Ver log"}</span>
                </button>
              )}
            </div>

            {liveBootstrapSteps.length > 0 && task.status === "preparing" && (
              <div className="space-y-1 font-mono text-[11px] text-secondary">
                {liveBootstrapSteps.map((step, idx) => (
                  <div key={`${step.label}-${idx}`} className="flex items-center gap-2">
                    <Loader2
                      className="h-3 w-3 animate-spin text-sky-500 shrink-0"
                      aria-hidden="true"
                    />
                    <span className="truncate">{step.label}</span>
                  </div>
                ))}
              </div>
            )}

            {showBootstrapLog && task.bootstrap_log && (
              <pre className="max-h-40 overflow-auto scrollbar-thin rounded-lg border border-border-subtle bg-elevated p-2.5 font-mono text-[11px] text-secondary whitespace-pre-wrap">
                {task.bootstrap_log}
              </pre>
            )}
          </div>
        )}

        {task.turns.map((turn) => (
          <CoderTurnCard
            key={turn.id}
            turn={turn}
            streamText={
              liveStreamByTurn[turn.id] ||
              (turn.status === "running" ? liveStreamByTurn.__active__ || "" : "")
            }
          />
        ))}

        <div ref={timelineEndRef} />
      </div>

      <footer className="border-t border-border-subtle bg-surface/90 px-4 py-3 space-y-2.5">
        <form onSubmit={handleSubmitRedirect} className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-medium text-muted">Siguiente turno:</span>
            {providerModels.length > 0 ? (
              <select
                aria-label="Modelo para el siguiente turno"
                disabled={sandboxUnavailable || busyAction === "redirect"}
                value={modelId}
                onChange={(e) => setModelId(e.target.value)}
                className="max-w-[200px] rounded-lg border border-border-strong bg-input px-2 py-1 text-[11px] text-foreground focus:border-accent"
              >
                {!hasModelInList && modelId && <option value={modelId}>{modelId}</option>}
                {providerModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.id}
                  </option>
                ))}
              </select>
            ) : (
              <input
                aria-label="Modelo para el siguiente turno"
                disabled={sandboxUnavailable || busyAction === "redirect"}
                value={modelId}
                onChange={(e) => setModelId(e.target.value)}
                placeholder="Modelo"
                className="w-40 rounded-lg border border-border-strong bg-input px-2 py-1 text-[11px] text-foreground placeholder:text-muted focus:border-accent"
              />
            )}

            <select
              aria-label="Variante de esfuerzo para el siguiente turno"
              disabled={sandboxUnavailable || busyAction === "redirect"}
              value={variant}
              onChange={(e) => setVariant(e.target.value)}
              className="rounded-lg border border-border-strong bg-input px-2 py-1 text-[11px] text-foreground focus:border-accent"
            >
              {CODER_VARIANTS.map((v) => (
                <option key={v} value={v}>
                  {VARIANT_LABELS[v] ?? v}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-2">
            <input
              aria-label={isActive ? "Frenar y redirigir" : "Pedir ajustes"}
              disabled={sandboxUnavailable || busyAction === "redirect"}
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              placeholder={
                isDiscarded
                  ? "Esta tarea fue descartada."
                  : isPreparing
                    ? "Esperando que termine de prepararse el sandbox…"
                    : isActive
                      ? 'Frenar y redirigir: ej. "Usá también el fallback de cookie…"'
                      : 'Pedir ajustes: ej. "Agregá validación para campos vacíos…"'
              }
              className="flex-1 rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={sandboxUnavailable || !instruction.trim() || busyAction === "redirect"}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-45 cursor-pointer"
            >
              {busyAction === "redirect" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <CornerDownLeft className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{isActive ? "Frenar y redirigir" : "Pedir ajustes"}</span>
            </button>
          </div>
        </form>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border-subtle">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={sandboxUnavailable}
              onClick={onOpenHandoff}
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-500/45 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-700 dark:text-amber-300 hover:bg-amber-500/25 disabled:opacity-40 cursor-pointer"
            >
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Pasar a otro agente</span>
            </button>

            <button
              type="button"
              disabled={sandboxUnavailable || busyAction === "run-tests"}
              onClick={() => void onRunTestsQuick()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-elevated px-3 py-1.5 text-xs font-medium text-foreground hover:bg-surface disabled:opacity-40 cursor-pointer"
            >
              {busyAction === "run-tests" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>Correr tests</span>
            </button>

            <button
              type="button"
              disabled={sandboxUnavailable || isActive}
              title={
                isActive
                  ? "Detené la tarea antes de publicar la rama para evitar commits parciales."
                  : isDiscarded
                    ? "Esta tarea fue descartada."
                    : "Publicar rama en el repositorio local"
              }
              onClick={onOpenPublish}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/45 bg-emerald-500/18 px-3 py-1.5 text-xs font-semibold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/28 disabled:opacity-40 cursor-pointer"
            >
              <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Publicar rama</span>
            </button>
          </div>

          <button
            type="button"
            disabled={isDiscarded || busyAction === "discard"}
            onClick={() => void onDiscard()}
            className="inline-flex items-center gap-1 rounded-xl border border-border-subtle px-2.5 py-1.5 text-xs font-medium text-muted hover:border-danger/50 hover:bg-danger/10 hover:text-danger disabled:opacity-40 cursor-pointer"
          >
            {busyAction === "discard" ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>Descartar</span>
          </button>
        </div>
      </footer>
    </section>
  );
}
