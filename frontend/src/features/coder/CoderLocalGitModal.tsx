"use client";

import {
  AlertTriangle,
  CheckCircle2,
  Download,
  GitBranch,
  GitCommitHorizontal,
  GitMerge,
  Loader2,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useDialog } from "@/components/ThemedDialog";
import { apiFetch, GitActionResult, LocalRepoGitOverview, LocalRepoItem } from "@/lib/api";

interface CoderLocalGitModalProps {
  open: boolean;
  projectId: string;
  repo: LocalRepoItem | null;
  onClose: () => void;
  onRepoMutated: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function CoderLocalGitModal({
  open,
  projectId,
  repo,
  onClose,
  onRepoMutated,
  onError,
}: CoderLocalGitModalProps) {
  const { confirm } = useDialog();
  const [overview, setOverview] = useState<LocalRepoGitOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [commitMessage, setCommitMessage] = useState("");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const loadOverview = useCallback(async () => {
    if (!repo) return;
    setLoading(true);
    try {
      const data = await apiFetch<LocalRepoGitOverview>(
        `/api/v1/projects/${projectId}/coder/repos/git-overview?repo_rel_path=${encodeURIComponent(repo.rel_path)}`
      );
      setOverview(data);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "No se pudo leer el estado de Git local";
      setFeedback({ kind: "err", text: msg });
      onError(msg);
    } finally {
      setLoading(false);
    }
  }, [projectId, repo, onError]);

  useEffect(() => {
    if (!open || !repo) return;
    setFeedback(null);
    void loadOverview();
  }, [open, repo, loadOverview]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open || !repo) return null;

  async function runAction(
    actionKey: string,
    path: string,
    body: Record<string, unknown>
  ): Promise<void> {
    setBusyAction(actionKey);
    setFeedback(null);
    onError(null);
    try {
      const res = await apiFetch<GitActionResult>(
        `/api/v1/projects/${projectId}/coder/repos/git/${path}`,
        {
          method: "POST",
          body: JSON.stringify(body),
        }
      );
      setOverview(res.overview);
      setFeedback({ kind: "ok", text: res.message });
      await onRepoMutated();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Error ejecutando acción de Git";
      setFeedback({ kind: "err", text: msg });
      onError(msg);
    } finally {
      setBusyAction(null);
    }
  }

  async function handleCheckout(branchName: string) {
    if (!repo) return;
    await runAction(`co:${branchName}`, "checkout", {
      repo_rel_path: repo.rel_path,
      branch_name: branchName,
    });
  }

  async function handleMerge(sourceBranch: string) {
    if (!repo || !overview) return;
    const ok = await confirm({
      title: `Mergear '${sourceBranch}' en '${overview.current_branch}'`,
      message: `Se va a mergear la rama '${sourceBranch}' dentro de '${overview.current_branch}' en tu repositorio local (${repo.name}). Si hay conflictos, el merge se abortará automáticamente sin dañar tu repo.`,
      confirmLabel: "Mergear ahora",
      cancelLabel: "Cancelar",
    });
    if (!ok) return;
    await runAction(`merge:${sourceBranch}`, "merge", {
      repo_rel_path: repo.rel_path,
      source_branch: sourceBranch,
      target_branch: overview.current_branch,
    });
  }

  async function handlePull() {
    if (!repo) return;
    await runAction("pull", "pull", { repo_rel_path: repo.rel_path });
  }

  async function handlePush() {
    if (!repo || !overview) return;
    const ok = await confirm({
      title: `Hacer push de '${overview.current_branch}'`,
      message: `Se va a subir la rama '${overview.current_branch}' al remoto origin (git push -u origin ${overview.current_branch}).`,
      confirmLabel: "Hacer push",
      cancelLabel: "Cancelar",
    });
    if (!ok) return;
    await runAction("push", "push", { repo_rel_path: repo.rel_path });
  }

  async function handleDeleteBranch(branchName: string) {
    if (!repo) return;
    const ok = await confirm({
      title: `Borrar rama '${branchName}'`,
      message: `Se eliminará la rama local '${branchName}' de ${repo.name}.`,
      confirmLabel: "Borrar rama",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!ok) return;
    await runAction(`del:${branchName}`, "delete-branch", {
      repo_rel_path: repo.rel_path,
      branch_name: branchName,
      force: false,
    });
  }

  async function handleCommit(e: FormEvent) {
    e.preventDefault();
    if (!repo) return;
    const msg = commitMessage.trim();
    if (!msg) return;
    await runAction("commit", "commit", {
      repo_rel_path: repo.rel_path,
      message: msg,
      stage_all: true,
    });
    setCommitMessage("");
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`Git local: ${repo.name}`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[86vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-border-strong bg-surface shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border-subtle px-5 py-3.5">
          <div className="flex items-center gap-2 min-w-0">
            <GitBranch className="h-4 w-4 text-accent shrink-0" aria-hidden="true" />
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold text-foreground">
                Git local · {repo.name}
              </h2>
              <p className="truncate text-[11px] text-muted">{repo.rel_path}</p>
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={loading || busyAction !== null}
              onClick={() => void handlePull()}
              title="Traer cambios remotos de forma segura (git pull --ff-only)"
              className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-medium text-foreground hover:border-accent disabled:opacity-40 cursor-pointer"
            >
              {busyAction === "pull" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>Pull</span>
            </button>
            <button
              type="button"
              disabled={loading || busyAction !== null || !overview}
              onClick={() => void handlePush()}
              title="Subir commits de la rama actual al remoto (git push -u origin)"
              className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-medium text-foreground hover:border-accent disabled:opacity-40 cursor-pointer"
            >
              {busyAction === "push" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>Push</span>
            </button>
            <button
              type="button"
              disabled={loading || busyAction !== null}
              onClick={() => void loadOverview()}
              title="Refrescar estado de Git"
              className="rounded-xl border border-border-strong bg-elevated p-1.5 text-muted hover:text-foreground disabled:opacity-40 cursor-pointer"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Cerrar panel Git local"
              className="rounded-xl p-1.5 text-muted hover:bg-elevated hover:text-foreground cursor-pointer"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
          {feedback && (
            <div
              className={`rounded-xl border px-3 py-2 text-xs font-medium ${
                feedback.kind === "ok"
                  ? "border-emerald-600/35 bg-emerald-500/12 text-emerald-800 dark:border-emerald-500/40 dark:text-emerald-300"
                  : "border-rose-600/35 bg-rose-500/12 text-rose-800 dark:border-rose-500/40 dark:text-rose-300"
              }`}
            >
              {feedback.text}
            </div>
          )}

          {loading && !overview ? (
            <div className="flex items-center justify-center gap-2 py-10 text-xs text-muted">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              <span>Consultando Git local…</span>
            </div>
          ) : overview ? (
            <>
              {/* Estado actual */}
              <section className="rounded-xl border border-border-subtle bg-elevated/50 p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] uppercase tracking-wide text-muted">
                      Rama activa:
                    </span>
                    <code className="rounded-lg bg-input px-2 py-0.5 text-xs font-semibold text-foreground">
                      {overview.current_branch}
                    </code>
                  </div>
                  {overview.is_clean ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-600/30 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800 dark:border-emerald-500/35 dark:text-emerald-300">
                      <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                      Árbol limpio
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-600/35 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-amber-900 dark:border-amber-500/35 dark:text-amber-300">
                      <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                      {overview.status_entries.length} cambio(s) sin guardar
                    </span>
                  )}
                </div>

                {!overview.is_clean && overview.status_entries.length > 0 && (
                  <>
                    <pre className="mt-2.5 max-h-32 overflow-auto rounded-lg border border-border-subtle bg-canvas/70 p-2.5 font-mono text-[11px] text-secondary">
                      {overview.status_entries.join("\n")}
                    </pre>
                    <form onSubmit={(e) => void handleCommit(e)} className="mt-2.5 flex gap-2">
                      <input
                        type="text"
                        value={commitMessage}
                        onChange={(e) => setCommitMessage(e.target.value)}
                        placeholder="Mensaje del commit (ej: wip: guardar cambios locales)"
                        maxLength={240}
                        disabled={busyAction !== null}
                        className="flex-1 rounded-xl border border-border-strong bg-input px-3 py-1.5 text-xs text-foreground placeholder:text-muted focus:border-accent focus:outline-none disabled:opacity-50"
                      />
                      <button
                        type="submit"
                        disabled={busyAction !== null || !commitMessage.trim()}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-white hover:opacity-90 disabled:opacity-40 cursor-pointer shrink-0"
                      >
                        {busyAction === "commit" ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                        ) : (
                          <GitCommitHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        <span>Hacer commit</span>
                      </button>
                    </form>
                  </>
                )}
              </section>

              {/* Ramas locales */}
              <section>
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">
                  Ramas locales ({overview.branches.length})
                </h3>
                <div className="space-y-1.5">
                  {overview.branches.map((b) => (
                    <div
                      key={b.name}
                      className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 ${
                        b.is_current
                          ? "border-accent/50 bg-accent/10"
                          : "border-border-subtle bg-elevated/40"
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <code className="truncate text-xs font-semibold text-foreground">
                            {b.name}
                          </code>
                          {b.is_current && (
                            <span className="rounded-full bg-accent/20 px-2 py-0.5 text-[10px] font-semibold text-accent">
                              actual
                            </span>
                          )}
                          {b.is_ade_branch && (
                            <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-800 dark:text-emerald-300">
                              ADE
                            </span>
                          )}
                        </div>
                        <p className="truncate text-[11px] text-muted">
                          <span className="font-mono">{b.last_commit_sha}</span> ·{" "}
                          {b.last_commit_subject}
                        </p>
                      </div>

                      {!b.is_current && (
                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            disabled={busyAction !== null || !overview.is_clean}
                            title={
                              overview.is_clean
                                ? `Cambiar a ${b.name}`
                                : "Guardá o descartá tus cambios locales antes de cambiar de rama"
                            }
                            onClick={() => void handleCheckout(b.name)}
                            className="rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-[11px] font-medium text-foreground hover:border-accent disabled:opacity-40 cursor-pointer"
                          >
                            {busyAction === `co:${b.name}` ? "…" : "Usar"}
                          </button>

                          <button
                            type="button"
                            disabled={busyAction !== null || !overview.is_clean}
                            title={
                              overview.is_clean
                                ? `Mergear ${b.name} dentro de ${overview.current_branch}`
                                : "Guardá o descartá tus cambios locales antes de mergear"
                            }
                            onClick={() => void handleMerge(b.name)}
                            className="inline-flex items-center gap-1 rounded-lg border border-emerald-600/35 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-500/25 disabled:opacity-40 cursor-pointer dark:border-emerald-500/40 dark:text-emerald-300"
                          >
                            <GitMerge className="h-3 w-3" aria-hidden="true" />
                            <span>
                              {busyAction === `merge:${b.name}`
                                ? "Mergeando…"
                                : `Mergear a ${overview.current_branch}`}
                            </span>
                          </button>

                          {b.is_ade_branch && (
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              title={`Borrar rama ${b.name}`}
                              aria-label={`Borrar rama ${b.name}`}
                              onClick={() => void handleDeleteBranch(b.name)}
                              className="rounded-lg border border-rose-600/35 bg-rose-500/10 p-1.5 text-rose-700 hover:bg-rose-500/20 disabled:opacity-40 cursor-pointer dark:border-rose-500/35 dark:text-rose-300"
                            >
                              <Trash2 className="h-3 w-3" aria-hidden="true" />
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </section>

              {/* Últimos commits */}
              <section>
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">
                  Últimos commits en {overview.current_branch}
                </h3>
                <div className="space-y-1">
                  {overview.recent_commits.map((c) => (
                    <div
                      key={c.sha}
                      className="flex items-center justify-between gap-2 rounded-lg border border-border-subtle/70 bg-elevated/30 px-3 py-1.5 text-xs"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <GitCommitHorizontal
                          className="h-3.5 w-3.5 text-muted shrink-0"
                          aria-hidden="true"
                        />
                        <code className="font-mono text-[11px] text-accent shrink-0">{c.sha}</code>
                        <span className="truncate text-foreground">{c.subject}</span>
                      </div>
                      <span className="shrink-0 text-[11px] text-muted">{c.relative_date}</span>
                    </div>
                  ))}
                </div>
              </section>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
