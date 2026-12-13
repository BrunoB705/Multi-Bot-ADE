"use client";

import {
  AlertCircle,
  Brain,
  Check,
  FileText,
  FlaskConical,
  Globe,
  Loader2,
  MessageSquare,
  Pencil,
  Search,
  Terminal,
  Trash2,
  Wrench,
} from "lucide-react";
import { BotAvatar } from "@/components/BotAvatar";
import { CodingTaskTurnItem } from "@/lib/api";

function StepKindIcon({ kind }: { kind: string }) {
  const cls = "h-3.5 w-3.5 shrink-0 text-muted";
  switch (kind) {
    case "read":
      return <FileText className={cls} aria-hidden="true" />;
    case "search":
      return <Search className={cls} aria-hidden="true" />;
    case "edit":
      return <Pencil className={cls} aria-hidden="true" />;
    case "delete":
      return <Trash2 className={cls} aria-hidden="true" />;
    case "command":
      return <Terminal className={cls} aria-hidden="true" />;
    case "test":
      return <FlaskConical className={cls} aria-hidden="true" />;
    case "fetch":
      return <Globe className={cls} aria-hidden="true" />;
    case "think":
      return <Brain className={cls} aria-hidden="true" />;
    default:
      return <Wrench className={cls} aria-hidden="true" />;
  }
}

function formatDurationMs(ms: number | null): string | null {
  if (ms == null || !Number.isFinite(ms)) return null;
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function getTurnKindLabel(kind: string): string {
  switch (kind) {
    case "initial":
      return "Inicial";
    case "redirect":
      return "Redirección";
    case "handoff":
      return "Posta";
    default:
      return kind;
  }
}

function getTurnStatusBadge(status: string): { label: string; cls: string } {
  switch (status) {
    case "running":
      return {
        label: "Corriendo",
        cls: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/35",
      };
    case "queued":
      return {
        label: "En cola",
        cls: "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400 border-indigo-500/35",
      };
    case "completed":
      return {
        label: "Completado",
        cls: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/35",
      };
    case "cancelled":
      return {
        label: "Detenido",
        cls: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/35",
      };
    case "failed":
      return {
        label: "Falló",
        cls: "bg-red-500/15 text-red-600 dark:text-red-400 border-red-500/35",
      };
    default:
      return {
        label: status,
        cls: "bg-elevated text-muted border-border-strong",
      };
  }
}

export function CoderTurnCard({
  turn,
  streamText,
}: {
  turn: CodingTaskTurnItem;
  streamText: string;
}) {
  const turnBadge = getTurnStatusBadge(turn.status);
  const showLiveCommentary = turn.status === "running" && streamText.trim().length > 0;
  const showSummary = Boolean(turn.summary_text && turn.summary_text.trim());

  return (
    <article className="rounded-2xl border border-border-subtle bg-surface/90 p-3.5 space-y-2.5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-border-subtle">
        <div className="flex flex-wrap items-center gap-2">
          <BotAvatar
            slug={turn.agent_slug ?? "coder"}
            name={turn.agent_name ?? undefined}
            color={turn.agent_avatar_color}
            status={turn.status === "running" ? "working" : undefined}
            size="xs"
          />
          <span className="text-xs font-semibold text-foreground">
            Turno {turn.turn_index} · @{turn.agent_slug ?? "agente"}
          </span>
          <span className="rounded-md border border-border-subtle bg-elevated px-1.5 py-0.5 text-[10px] font-medium text-secondary">
            {getTurnKindLabel(turn.kind)}
          </span>
          {turn.model_id && (
            <span className="font-mono text-[10px] text-muted">
              {turn.model_id}
              {turn.reasoning_effort ? ` · ${turn.reasoning_effort}` : ""}
            </span>
          )}
        </div>

        <span
          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${turnBadge.cls}`}
        >
          {turn.status === "running" && (
            <Loader2 className="h-2.5 w-2.5 animate-spin" aria-hidden="true" />
          )}
          <span>{turnBadge.label}</span>
        </span>
      </div>

      <div className="rounded-xl border border-border-subtle bg-user-bubble/60 px-3 py-2 text-xs text-foreground whitespace-pre-wrap">
        {turn.prompt}
      </div>

      {turn.steps.length > 0 && (
        <div className="rounded-xl border border-border-subtle bg-elevated/70 p-2.5 space-y-1.5 font-mono text-[11px]">
          {turn.steps.map((step, idx) => {
            const dur = formatDurationMs(step.duration_ms);
            return (
              <div
                key={`${turn.id}-step-${idx}`}
                className="flex items-start gap-2 leading-snug"
              >
                <span className="mt-0.5 shrink-0">
                  {step.status === "running" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" aria-hidden="true" />
                  ) : step.status === "failed" ? (
                    <AlertCircle className="h-3.5 w-3.5 text-danger" aria-hidden="true" />
                  ) : (
                    <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
                  )}
                </span>
                <StepKindIcon kind={step.kind} />
                <span className="text-foreground break-words flex-1">{step.label}</span>
                {dur && <span className="text-[10px] text-muted shrink-0">({dur})</span>}
              </div>
            );
          })}
        </div>
      )}

      {turn.status === "running" && turn.steps.length === 0 && !showLiveCommentary && (
        <div className="flex items-center gap-2 text-xs text-muted px-1">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" aria-hidden="true" />
          <span>El agente está analizando el repositorio…</span>
        </div>
      )}

      {showLiveCommentary && (
        <div className="rounded-xl border-l-2 border-accent bg-accent/8 px-3 py-2 text-xs text-foreground space-y-1">
          <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-accent">
            <MessageSquare className="h-3 w-3" aria-hidden="true" />
            <span>En vivo</span>
          </div>
          <div className="whitespace-pre-wrap leading-relaxed">{streamText}</div>
        </div>
      )}

      {showSummary && !showLiveCommentary && (
        <div className="rounded-xl border border-border-subtle bg-ai-bubble px-3 py-2.5 text-xs text-foreground whitespace-pre-wrap leading-relaxed">
          {turn.summary_text}
        </div>
      )}
    </article>
  );
}
