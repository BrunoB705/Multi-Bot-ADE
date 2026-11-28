"use client";

import { Bell, Check, GitBranch, X } from "lucide-react";
import { useState } from "react";
import { ActiveInboxData, apiFetch } from "@/lib/api";

interface ActiveInboxDrawerProps {
  open: boolean;
  inbox: ActiveInboxData | null;
  notificationsEnabled: boolean;
  onToggleNotifications: () => void;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onJumpToProject: (projectId: string, tab: "settings" | "pending" | "chat") => void;
}

export function ActiveInboxDrawer({
  open,
  inbox,
  notificationsEnabled,
  onToggleNotifications,
  onClose,
  onRefresh,
  onJumpToProject,
}: ActiveInboxDrawerProps) {
  const [replyText, setReplyText] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  if (!open) return null;

  async function decideApproval(
    projectId: string,
    approvalId: string,
    argsSha: string,
    decision: "approved" | "rejected"
  ) {
    setBusyId(approvalId);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/approvals/${approvalId}/decide`, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ decision, expected_args_sha256: argsSha }),
      });
      await onRefresh();
    } finally {
      setBusyId(null);
    }
  }

  async function respondTask(projectId: string, taskId: string) {
    const text = (replyText[taskId] || "").trim();
    if (!text) return;
    setBusyId(taskId);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/tasks/${taskId}/respond`, {
        method: "POST",
        body: JSON.stringify({ response_text: text }),
      });
      setReplyText((prev) => ({ ...prev, [taskId]: "" }));
      await onRefresh();
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Bandeja activa global"
      className="fixed inset-0 z-50 flex justify-end bg-black/45 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md h-full bg-surface border-l border-border-strong shadow-2xl flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-2 border-b border-border-subtle px-4 py-3">
          <div className="flex items-center gap-2">
            <Bell className="h-4 w-4 text-accent" aria-hidden="true" />
            <h2 className="text-sm font-semibold text-foreground">
              Bandeja Activa ({inbox?.total_pending ?? 0})
            </h2>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onToggleNotifications}
              className={`rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                notificationsEnabled
                  ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/45 dark:bg-emerald-500/15 dark:text-emerald-300"
                  : "border-border-strong bg-elevated text-secondary hover:text-foreground"
              }`}
            >
              Push Web: {notificationsEnabled ? "ON" : "OFF"}
            </button>
            <button
              type="button"
              aria-label="Cerrar bandeja activa"
              onClick={onClose}
              className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {!inbox ||
          (inbox.approvals.length === 0 &&
            inbox.human_input_tasks.length === 0 &&
            inbox.ready_worktrees.length === 0) ? (
            <p className="py-10 text-center text-xs text-muted">
              Todo al día. No tenés aprobaciones, preguntas pendientes ni worktrees sin revisar.
            </p>
          ) : (
            <>
              {inbox.approvals.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">
                    Aprobaciones ({inbox.approvals.length})
                  </h3>
                  {inbox.approvals.map((a) => (
                    <div
                      key={a.id}
                      className="rounded-xl border border-amber-200 dark:border-amber-500/35 bg-elevated p-3 space-y-2 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-foreground">
                          @{a.agent_slug} · {a.tool_name}.{a.action_name}
                        </span>
                        <span className="text-[11px] text-muted">{a.project_name}</span>
                      </div>
                      <pre className="rounded-lg bg-surface p-2 font-mono text-[11px] text-secondary overflow-x-auto max-h-28">
                        {JSON.stringify(a.redacted_args_json, null, 2)}
                      </pre>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={busyId === a.id}
                          onClick={() =>
                            void decideApproval(a.project_id, a.id, a.args_sha256, "approved")
                          }
                          className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-success py-1.5 text-xs font-semibold text-white hover:opacity-90 disabled:opacity-40 cursor-pointer"
                        >
                          <Check className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Aprobar</span>
                        </button>
                        <button
                          type="button"
                          disabled={busyId === a.id}
                          onClick={() =>
                            void decideApproval(a.project_id, a.id, a.args_sha256, "rejected")
                          }
                          className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/40 dark:bg-red-500/10 py-1.5 text-xs font-semibold text-red-700 dark:text-red-300 disabled:opacity-40 cursor-pointer"
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Rechazar</span>
                        </button>
                      </div>
                    </div>
                  ))}
                </section>
              )}

              {inbox.human_input_tasks.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-accent">
                    Preguntas de agentes ({inbox.human_input_tasks.length})
                  </h3>
                  {inbox.human_input_tasks.map((t) => (
                    <div
                      key={t.id}
                      className="rounded-xl border border-indigo-200 dark:border-sky-500/35 bg-elevated p-3 space-y-2 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-foreground">{t.title}</span>
                        <span className="text-[11px] text-muted">{t.project_name}</span>
                      </div>
                      <p className="text-secondary">{t.question_prompt}</p>
                      <div className="flex gap-1.5">
                        <input
                          aria-label={`Responder a ${t.title}`}
                          value={replyText[t.id] || ""}
                          onChange={(e) =>
                            setReplyText((prev) => ({ ...prev, [t.id]: e.target.value }))
                          }
                          placeholder="Tu respuesta..."
                          className="flex-1 rounded-lg border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground"
                        />
                        <button
                          type="button"
                          disabled={busyId === t.id}
                          onClick={() => void respondTask(t.project_id, t.id)}
                          className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
                        >
                          Enviar
                        </button>
                      </div>
                    </div>
                  ))}
                </section>
              )}

              {inbox.ready_worktrees.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-emerald-700 dark:text-emerald-300">
                    Worktrees con cambios listos ({inbox.ready_worktrees.length})
                  </h3>
                  {inbox.ready_worktrees.map((w) => (
                    <div
                      key={w.id}
                      className="rounded-xl border border-border-subtle bg-elevated p-3 space-y-1.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="inline-flex items-center gap-1 font-mono font-semibold text-foreground">
                          <GitBranch className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                          @{w.agent_slug} · {w.branch_name}
                        </span>
                        <span className="text-[11px] text-muted">{w.project_name}</span>
                      </div>
                      <p className="text-secondary whitespace-pre-wrap">{w.change_summary}</p>
                      <button
                        type="button"
                        onClick={() => {
                          onJumpToProject(w.project_id, "settings");
                          onClose();
                        }}
                        className="text-[11px] font-semibold text-accent hover:underline cursor-pointer"
                      >
                        Revisar diff / Mergear en Settings →
                      </button>
                    </div>
                  ))}
                </section>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
