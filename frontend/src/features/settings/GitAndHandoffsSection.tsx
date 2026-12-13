"use client";

import { GitBranch, GitMerge, RefreshCw, Sparkles, Trash2, Workflow } from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  AgentProfile,
  apiFetch,
  HandoffRuleItem,
  SecretItem,
  WorktreeItem,
} from "@/lib/api";

interface GitAndHandoffsSectionProps {
  projectId: string;
  agents: AgentProfile[];
  secrets: SecretItem[];
  refreshTrigger?: number;
  onError: (msg: string | null) => void;
}

const inputClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";
const selectClass =
  "w-full rounded-xl border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground focus:border-accent";

export function GitAndHandoffsSection({
  projectId,
  agents,
  secrets,
  refreshTrigger = 0,
  onError,
}: GitAndHandoffsSectionProps) {
  const [gitStatus, setGitStatus] = useState<{
    attached: boolean;
    git_repo_url?: string | null;
    git_local_path?: string | null;
    git_default_branch?: string;
    status?: { branch?: string; head_commit?: string; is_clean?: boolean; dirty_files?: string[] };
  } | null>(null);
  const [repoUrl, setRepoUrl] = useState("");
  const [localRelPath, setLocalRelPath] = useState("");
  const [defaultBranch, setDefaultBranch] = useState("main");
  const [gitCredId, setGitCredId] = useState("");
  const [gitBusy, setGitBusy] = useState(false);
  const [gitMsg, setGitMsg] = useState<string | null>(null);

  const [worktrees, setWorktrees] = useState<WorktreeItem[]>([]);
  const [wtAgentId, setWtAgentId] = useState("");
  const [summarizingWtId, setSummarizingWtId] = useState<string | null>(null);
  const [diffModal, setDiffModal] = useState<{
    branch: string;
    diffText: string;
    summary?: string | null;
  } | null>(null);

  const [rules, setRules] = useState<HandoffRuleItem[]>([]);
  const [ruleName, setRuleName] = useState("");
  const [ruleSourceId, setRuleSourceId] = useState("");
  const [ruleTargetId, setRuleTargetId] = useState("");
  const [ruleCondition, setRuleCondition] = useState<
    "always" | "keyword_match" | "approved" | "on_changes"
  >("always");
  const [ruleConditionValue, setRuleConditionValue] = useState("");
  const [rulePrompt, setRulePrompt] = useState("");
  const [ruleRequiresApproval, setRuleRequiresApproval] = useState(false);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));

  const loadAll = useCallback(async () => {
    try {
      const [st, wts, rls] = await Promise.all([
        apiFetch<typeof gitStatus>(`/api/v1/projects/${projectId}/git/status`),
        apiFetch<WorktreeItem[]>(`/api/v1/projects/${projectId}/git/worktrees`),
        apiFetch<HandoffRuleItem[]>(`/api/v1/projects/${projectId}/handoff-rules`),
      ]);
      setGitStatus(st);
      setWorktrees(wts);
      setRules(rls);
    } catch {
      // Silencioso en carga inicial
    }
  }, [projectId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll, refreshTrigger]);

  async function handleAttachRepo(e: FormEvent) {
    e.preventDefault();
    if (!repoUrl.trim() && !localRelPath.trim()) return;
    setGitBusy(true);
    setGitMsg(null);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/git/attach`, {
        method: "POST",
        body: JSON.stringify({
          repo_url: repoUrl.trim() || null,
          local_relative_path: localRelPath.trim() || null,
          default_branch: defaultBranch.trim() || "main",
          credential_id: gitCredId || null,
        }),
      });
      setRepoUrl("");
      setLocalRelPath("");
      setGitMsg("Repositorio Git anclado correctamente.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo anclar el repositorio Git");
    } finally {
      setGitBusy(false);
    }
  }

  async function handleSyncRepo() {
    setGitBusy(true);
    setGitMsg(null);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/git/sync`, { method: "POST" });
      setGitMsg("Repositorio sincronizado.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Error al sincronizar el repo");
    } finally {
      setGitBusy(false);
    }
  }

  async function handleDetachRepo() {
    setGitBusy(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/git/detach`, { method: "DELETE" });
      setGitMsg("Repositorio desvinculado.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo desvincular");
    } finally {
      setGitBusy(false);
    }
  }

  async function handleCreateWorktree(e: FormEvent) {
    e.preventDefault();
    if (!wtAgentId) return;
    setGitBusy(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/git/worktrees`, {
        method: "POST",
        body: JSON.stringify({ agent_id: wtAgentId }),
      });
      setWtAgentId("");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear el worktree");
    } finally {
      setGitBusy(false);
    }
  }

  async function handleViewDiff(wt: WorktreeItem) {
    onError(null);
    try {
      const res = await apiFetch<{
        branch_name: string;
        diff_text: string;
        change_summary?: string | null;
      }>(`/api/v1/projects/${projectId}/git/worktrees/${wt.id}/diff`);
      setDiffModal({
        branch: res.branch_name,
        diffText: res.diff_text || "(Sin diff textual pendiente)",
        summary: res.change_summary,
      });
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo leer el diff");
    }
  }

  async function handleSummarizeWorktree(wtId: string) {
    setGitBusy(true);
    setSummarizingWtId(wtId);
    setGitMsg(null);
    onError(null);
    try {
      const updated = await apiFetch<WorktreeItem>(
        `/api/v1/projects/${projectId}/git/worktrees/${wtId}/summarize`,
        {
          method: "POST",
        }
      );
      setWorktrees((prev) => prev.map((w) => (w.id === wtId ? updated : w)));
      setGitMsg("Resumen de cambios actualizado.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo resumir el worktree");
    } finally {
      setSummarizingWtId(null);
      setGitBusy(false);
    }
  }

  async function handleMergeWorktree(wtId: string) {
    setGitBusy(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/git/worktrees/${wtId}/merge`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      setGitMsg("Worktree mergeado a la rama base.");
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Error al mergear el worktree");
    } finally {
      setGitBusy(false);
    }
  }

  async function handleDiscardWorktree(wtId: string) {
    setGitBusy(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/git/worktrees/${wtId}`, {
        method: "DELETE",
      });
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo descartar el worktree");
    } finally {
      setGitBusy(false);
    }
  }

  async function handleCreateRule(e: FormEvent) {
    e.preventDefault();
    if (!ruleName.trim() || !ruleSourceId || !ruleTargetId) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/handoff-rules`, {
        method: "POST",
        body: JSON.stringify({
          name: ruleName.trim(),
          source_agent_id: ruleSourceId,
          target_agent_id: ruleTargetId,
          condition_type: ruleCondition,
          condition_value: ruleConditionValue.trim(),
          prompt_template: rulePrompt.trim(),
          requires_approval: ruleRequiresApproval,
        }),
      });
      setRuleName("");
      setRuleConditionValue("");
      setRulePrompt("");
      setRuleRequiresApproval(false);
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear la regla de handoff");
    }
  }

  async function handleToggleRule(rule: HandoffRuleItem) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/handoff-rules/${rule.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_enabled: !rule.is_enabled }),
      });
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar la regla");
    }
  }

  async function handleDeleteRule(ruleId: string) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/handoff-rules/${ruleId}`, {
        method: "DELETE",
      });
      await loadAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la regla");
    }
  }

  return (
    <div className="md:col-span-2 grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6 items-start">
      {/* Git & Worktrees */}
      <section className="rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-5 space-y-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-accent" aria-hidden="true" />
            <h3 className="text-sm font-semibold text-foreground">
              Repositorio Git y Worktrees Aislados por Agente
            </h3>
          </div>
          {gitStatus?.attached && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={gitBusy}
                onClick={() => void handleSyncRepo()}
                className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-xs font-medium text-foreground hover:bg-canvas cursor-pointer"
              >
                <RefreshCw className="h-3 w-3" aria-hidden="true" />
                <span>Sincronizar</span>
              </button>
              <button
                type="button"
                disabled={gitBusy}
                onClick={() => void handleDetachRepo()}
                className="rounded-lg border border-red-300 bg-red-50 dark:border-red-500/40 dark:bg-red-500/10 px-2.5 py-1 text-xs font-medium text-red-700 dark:text-red-300 cursor-pointer"
              >
                Desvincular
              </button>
            </div>
          )}
        </div>

        {gitStatus?.attached ? (
          <div className="rounded-xl border border-border-subtle bg-elevated p-3 text-xs space-y-1">
            <p className="font-mono text-foreground">
              Rama: <strong>{gitStatus.status?.branch || gitStatus.git_default_branch}</strong>{" "}
              {gitStatus.status?.head_commit ? `(${gitStatus.status.head_commit})` : ""}
            </p>
            <p className="text-muted truncate">
              {gitStatus.git_repo_url || gitStatus.git_local_path}
            </p>
          </div>
        ) : (
          <form onSubmit={handleAttachRepo} className="grid gap-2 sm:grid-cols-2">
            <input
              aria-label="URL del repositorio Git"
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              placeholder="URL HTTPS (https://github.com/usuario/repo.git)"
              className={inputClass}
            />
            <input
              aria-label="O ruta local dentro de sandbox_workspace"
              value={localRelPath}
              onChange={(e) => setLocalRelPath(e.target.value)}
              placeholder="O carpeta local en sandbox_workspace (ej: mi-repo)"
              className={inputClass}
            />
            <input
              aria-label="Rama base por defecto"
              value={defaultBranch}
              onChange={(e) => setDefaultBranch(e.target.value)}
              placeholder="Rama base (ej: main)"
              className={inputClass}
            />
            <select
              aria-label="Credencial Git (opcional)"
              value={gitCredId}
              onChange={(e) => setGitCredId(e.target.value)}
              className={selectClass}
            >
              <option value="">Sin credencial (repo público o local)</option>
              {secrets.map((s) => (
                <option key={s.id} value={s.id}>
                  Token: {s.name}
                </option>
              ))}
            </select>
            <div className="sm:col-span-2">
              <button
                type="submit"
                disabled={gitBusy || (!repoUrl.trim() && !localRelPath.trim())}
                className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
              >
                {gitBusy ? "Anclando..." : "Anclar repositorio Git"}
              </button>
            </div>
          </form>
        )}

        {gitMsg && (
          <p role="status" className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
            {gitMsg}
          </p>
        )}

        {gitStatus?.attached && (
          <div className="space-y-3 pt-2 border-t border-border-subtle">
            <form onSubmit={handleCreateWorktree} className="flex flex-wrap gap-2">
              <select
                aria-label="Agente para nuevo worktree"
                value={wtAgentId}
                onChange={(e) => setWtAgentId(e.target.value)}
                className="flex-1 min-w-[180px] rounded-xl border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground"
              >
                <option value="">Elegí un agente para aislar en worktree...</option>
                {agents.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name} (@{a.slug})
                  </option>
                ))}
              </select>
              <button
                type="submit"
                disabled={gitBusy || !wtAgentId}
                className="rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
              >
                + Crear worktree aislado
              </button>
            </form>

            {worktrees.length > 0 && (
              <ul className="space-y-2">
                {worktrees.map((wt) => (
                  <li
                    key={wt.id}
                    className="rounded-xl border border-border-subtle bg-elevated p-3 space-y-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-foreground">
                        @{wt.agent_slug || "agente"} · {wt.branch_name}
                      </span>
                      <span className="rounded-full border border-border-subtle bg-surface px-2 py-0.5 font-mono text-[10px] uppercase text-muted">
                        {wt.status}
                      </span>
                    </div>
                    {wt.change_summary && (
                      <p className="rounded-lg border border-border-subtle bg-surface p-2.5 text-secondary whitespace-pre-wrap">
                        {wt.change_summary}
                      </p>
                    )}
                    {wt.files_changed.length > 0 && (
                      <p className="font-mono text-[11px] text-muted">
                        Archivos: {wt.files_changed.join(", ")}
                      </p>
                    )}
                    {wt.status === "active" && (
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <button
                          type="button"
                          onClick={() => void handleViewDiff(wt)}
                          className="rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-xs font-medium text-foreground hover:bg-canvas cursor-pointer"
                        >
                          Ver Diff
                        </button>
                        <button
                          type="button"
                          disabled={gitBusy}
                          onClick={() => void handleSummarizeWorktree(wt.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent hover:bg-accent/20 disabled:opacity-50 cursor-pointer"
                        >
                          <Sparkles
                            className={`h-3 w-3 ${summarizingWtId === wt.id ? "animate-pulse" : ""}`}
                            aria-hidden="true"
                          />
                          <span>
                            {summarizingWtId === wt.id ? "Resumiendo..." : "Resumir cambios"}
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={gitBusy}
                          onClick={() => void handleMergeWorktree(wt.id)}
                          className="inline-flex items-center gap-1 rounded-lg bg-success px-2.5 py-1 text-xs font-semibold text-white hover:opacity-90 cursor-pointer"
                        >
                          <GitMerge className="h-3 w-3" aria-hidden="true" />
                          <span>Mergear a {wt.base_branch}</span>
                        </button>
                        <button
                          type="button"
                          disabled={gitBusy}
                          onClick={() => void handleDiscardWorktree(wt.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/40 dark:bg-red-500/10 px-2.5 py-1 text-xs font-medium text-red-700 dark:text-red-300 cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" aria-hidden="true" />
                          <span>Descartar</span>
                        </button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {diffModal && (
          <div className="rounded-xl border border-accent/40 bg-canvas p-3 space-y-2 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-mono font-semibold text-accent">Diff: {diffModal.branch}</span>
              <button
                type="button"
                onClick={() => setDiffModal(null)}
                className="text-muted hover:text-foreground cursor-pointer"
              >
                Cerrar
              </button>
            </div>
            <pre className="max-h-64 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-[11px] text-slate-100">
              {diffModal.diffText}
            </pre>
          </div>
        )}
      </section>

      {/* Reglas de Handoff Declarativas */}
      <section className="rounded-2xl border border-border-subtle border-l-4 border-l-info bg-surface p-5 space-y-4 shadow-xs">
        <div className="flex items-center gap-2">
          <Workflow className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-foreground">
            Flujos y Reglas de Handoff Declarativas ({rules.length})
          </h3>
        </div>
        <p className="text-xs text-muted">
          Definí transiciones automáticas entre agentes (ej: cuando @coder termina → dispara a
          @reviewer; si aprueba → pasa a @qa). Si no creás reglas, el equipo opera libremente.
        </p>
        <form onSubmit={handleCreateRule} className="grid gap-2 sm:grid-cols-2">
          <input
            aria-label="Nombre de la regla"
            value={ruleName}
            onChange={(e) => setRuleName(e.target.value)}
            placeholder="Nombre (ej: Coder → Reviewer)"
            className={inputClass}
          />
          <select
            aria-label="Condición de disparo"
            value={ruleCondition}
            onChange={(e) =>
              setRuleCondition(
                e.target.value as "always" | "keyword_match" | "approved" | "on_changes"
              )
            }
            className={selectClass}
          >
            <option value="always">Siempre al terminar</option>
            <option value="approved">Si responde aprobado / LGTM</option>
            <option value="keyword_match">Si contiene palabra clave</option>
            <option value="on_changes">Solo si modificó archivos en worktree</option>
          </select>
          <select
            aria-label="Agente origen"
            value={ruleSourceId}
            onChange={(e) => setRuleSourceId(e.target.value)}
            className={selectClass}
          >
            <option value="">Agente origen...</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                Cuando termina @{a.slug}
              </option>
            ))}
          </select>
          <select
            aria-label="Agente destino"
            value={ruleTargetId}
            onChange={(e) => setRuleTargetId(e.target.value)}
            className={selectClass}
          >
            <option value="">Agente destino...</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                Disparar a @{a.slug}
              </option>
            ))}
          </select>
          {(ruleCondition === "keyword_match" || ruleCondition === "approved") && (
            <input
              aria-label="Palabra clave (opcional)"
              value={ruleConditionValue}
              onChange={(e) => setRuleConditionValue(e.target.value)}
              placeholder="Palabra clave (ej: APROBADO)"
              className={inputClass}
            />
          )}
          <input
            aria-label="Instrucción para el agente destino"
            value={rulePrompt}
            onChange={(e) => setRulePrompt(e.target.value)}
            placeholder="Instrucción opcional (ej: Revisá el diff y validá tests)"
            className={inputClass}
          />
          <label className="sm:col-span-2 flex items-center gap-2 text-xs text-secondary cursor-pointer">
            <input
              type="checkbox"
              checked={ruleRequiresApproval}
              onChange={(e) => setRuleRequiresApproval(e.target.checked)}
            />
            <span>Pedir aprobación humana antes de pasar al agente destino</span>
          </label>
          <div className="sm:col-span-2">
            <button
              type="submit"
              disabled={!ruleName.trim() || !ruleSourceId || !ruleTargetId}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
            >
              Crear regla de handoff
            </button>
          </div>
        </form>

        {rules.length > 0 && (
          <ul className="space-y-1.5 text-xs">
            {rules.map((r) => (
              <li
                key={r.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-2"
              >
                <div className="min-w-0">
                  <p className="font-semibold text-foreground">
                    {r.name}{" "}
                    <span className="font-mono font-normal text-accent">
                      (@{agentsById[r.source_agent_id]?.slug || "?"} → @
                      {agentsById[r.target_agent_id]?.slug || "?"})
                    </span>
                  </p>
                  <p className="text-[11px] text-muted">
                    Condición: {r.condition_type}
                    {r.condition_value ? ` (${r.condition_value})` : ""}
                    {r.requires_approval ? " · Requiere aprobación humana" : ""}
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => void handleToggleRule(r)}
                    className={`rounded-lg border px-2 py-0.5 text-[11px] font-medium cursor-pointer ${
                      r.is_enabled
                        ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300"
                        : "border-border-strong bg-surface text-muted"
                    }`}
                  >
                    {r.is_enabled ? "Activa" : "Pausada"}
                  </button>
                  <button
                    type="button"
                    aria-label={`Eliminar regla ${r.name}`}
                    onClick={() => void handleDeleteRule(r.id)}
                    className="rounded-lg p-1 text-muted hover:text-danger cursor-pointer"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
