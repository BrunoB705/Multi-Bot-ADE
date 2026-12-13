"use client";

import { Loader2, Plus, X } from "lucide-react";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  AgentProfile,
  CodingTaskCreateRequestBody,
  LocalRepoItem,
  ProviderItem,
  ProviderModelItem,
} from "@/lib/api";
import {
  coderModalFieldClass,
  getAgentDefaultEffort,
  isQaOrReviewer,
  ProviderModelFields,
} from "./coderModalShared";

export { HandoffTaskModal, PublishBranchModal } from "./CoderActionModals";
export type { HandoffTaskModalProps, PublishBranchModalProps } from "./CoderActionModals";
export { VARIANT_LABELS } from "./coderModalShared";

export interface NewCodingTaskModalProps {
  open: boolean;
  onClose: () => void;
  repos: LocalRepoItem[];
  activeRepoRelPath: string;
  cliAgents: AgentProfile[];
  cliProviders: ProviderItem[];
  modelsByProvider: Record<string, ProviderModelItem[]>;
  loadingProviders: Record<string, boolean>;
  onFetchProviderModels: (providerId: string, force?: boolean) => void;
  onSubmit: (body: CodingTaskCreateRequestBody) => Promise<void>;
}

export function NewCodingTaskModal({
  open,
  onClose,
  repos,
  activeRepoRelPath,
  cliAgents,
  cliProviders,
  modelsByProvider,
  loadingProviders,
  onFetchProviderModels,
  onSubmit,
}: NewCodingTaskModalProps) {
  const [repoRelPath, setRepoRelPath] = useState("");
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [agentId, setAgentId] = useState("");
  const [providerId, setProviderId] = useState("");
  const [modelId, setModelId] = useState("");
  const [variant, setVariant] = useState("default");
  const [baseBranch, setBaseBranch] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const wasOpenRef = useRef(false);

  const selectedRepo = useMemo(
    () => repos.find((r) => r.rel_path === repoRelPath) ?? repos[0] ?? null,
    [repos, repoRelPath]
  );

  useEffect(() => {
    const justOpened = open && !wasOpenRef.current;
    wasOpenRef.current = open;
    if (!justOpened) return;

    const defaultRepo =
      (activeRepoRelPath && repos.some((r) => r.rel_path === activeRepoRelPath)
        ? activeRepoRelPath
        : repos[0]?.rel_path) ?? "";
    const defaultAgent =
      cliAgents.find((a) => !isQaOrReviewer(a)) ?? cliAgents[0] ?? undefined;
    const defaultPid = defaultAgent?.provider_connection_id ?? cliProviders[0]?.id ?? "";

    setRepoRelPath(defaultRepo);
    setTitle("");
    setPrompt("");
    setAgentId(defaultAgent?.id ?? "");
    setProviderId(defaultPid);
    setModelId(defaultAgent?.model_id ?? "");
    setVariant(getAgentDefaultEffort(defaultAgent));
    setBaseBranch("");
    setLocalError(null);
    if (defaultPid) {
      onFetchProviderModels(defaultPid);
    }
  }, [open, activeRepoRelPath, repos, cliAgents, cliProviders, onFetchProviderModels]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, submitting, onClose]);

  if (!open) return null;

  function handleAgentChange(nextAgentId: string) {
    setAgentId(nextAgentId);
    const ag = cliAgents.find((a) => a.id === nextAgentId);
    if (!ag) return;
    const nextPid = ag.provider_connection_id ?? providerId;
    setProviderId(nextPid);
    setModelId(ag.model_id || "");
    setVariant(getAgentDefaultEffort(ag));
    if (nextPid) onFetchProviderModels(nextPid);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!repoRelPath || !title.trim() || !prompt.trim() || !agentId) return;
    setSubmitting(true);
    setLocalError(null);
    try {
      await onSubmit({
        repo_rel_path: repoRelPath,
        title: title.trim(),
        prompt: prompt.trim(),
        agent_id: agentId,
        provider_connection_id: providerId || null,
        model_id: modelId.trim() || null,
        reasoning_effort: variant || "default",
        base_branch: baseBranch.trim() || null,
      });
      onClose();
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "No se pudo crear la tarea de código");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      data-dialog-overlay="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={() => !submitting && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="coder-new-task-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl rounded-2xl border border-border-strong bg-surface p-5 shadow-2xl space-y-4 text-foreground max-h-[90vh] overflow-y-auto scrollbar-thin"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-accent/15 text-accent">
              <Plus className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <h2 id="coder-new-task-title" className="text-sm font-semibold text-foreground">
                Nueva tarea de código
              </h2>
              <p className="text-[11px] text-muted">
                Se creará un sandbox aislado con su propia rama{" "}
                <code className="font-mono">ade/...</code> sin tocar tu repo local.
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Cerrar modal"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {cliAgents.length === 0 ? (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-xs text-foreground space-y-1">
            <p className="font-semibold">No hay agentes CLI/ACP habilitados</p>
            <p className="text-secondary">
              Modo Coder requiere al menos un agente configurado con un proveedor CLI/ACP
              habilitado (OpenCode CLI, Claude Code, Codex CLI, Gemini o Antigravity ACP).
              Configuralo desde la vista <strong>Configurar</strong>.
            </p>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3.5">
            {localError && (
              <div className="rounded-xl border border-danger/40 bg-danger/10 p-3 text-xs text-danger">
                {localError}
              </div>
            )}

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <div className="space-y-1">
                <label
                  htmlFor="new-task-repo"
                  className="block text-[11px] font-medium text-secondary"
                >
                  Repositorio local
                </label>
                <select
                  id="new-task-repo"
                  required
                  disabled={submitting}
                  value={repoRelPath}
                  onChange={(e) => setRepoRelPath(e.target.value)}
                  className={coderModalFieldClass}
                >
                  {repos.map((r) => (
                    <option key={r.rel_path} value={r.rel_path}>
                      {r.name} ({r.current_branch})
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <label
                  htmlFor="new-task-base-branch"
                  className="block text-[11px] font-medium text-secondary"
                >
                  Rama base (opcional)
                </label>
                <input
                  id="new-task-base-branch"
                  disabled={submitting}
                  value={baseBranch}
                  onChange={(e) => setBaseBranch(e.target.value)}
                  placeholder={selectedRepo?.default_base_branch || "main"}
                  className={coderModalFieldClass}
                />
              </div>
            </div>

            <div className="space-y-1">
              <label
                htmlFor="new-task-title"
                className="block text-[11px] font-medium text-secondary"
              >
                Título de la tarea
              </label>
              <input
                id="new-task-title"
                required
                maxLength={200}
                disabled={submitting}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Ej. Corregir refresh token OAuth en cambio de zona horaria"
                className={coderModalFieldClass}
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="new-task-prompt"
                className="block text-[11px] font-medium text-secondary"
              >
                Instrucciones para el agente
              </label>
              <textarea
                id="new-task-prompt"
                required
                rows={4}
                disabled={submitting}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Describí qué hay que implementar, archivos relevantes, criterios de aceptación o tests esperados..."
                className={`${coderModalFieldClass} resize-y`}
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="new-task-agent"
                className="block text-[11px] font-medium text-secondary"
              >
                Agente inicial (CLI/ACP)
              </label>
              <select
                id="new-task-agent"
                required
                disabled={submitting}
                value={agentId}
                onChange={(e) => handleAgentChange(e.target.value)}
                className={coderModalFieldClass}
              >
                {cliAgents.map((a) => (
                  <option key={a.id} value={a.id}>
                    @{a.slug} — {a.name}
                  </option>
                ))}
              </select>
            </div>

            <ProviderModelFields
              idPrefix="new-task"
              cliProviders={cliProviders}
              providerId={providerId}
              onProviderChange={setProviderId}
              modelId={modelId}
              onModelChange={setModelId}
              variant={variant}
              onVariantChange={setVariant}
              modelsByProvider={modelsByProvider}
              loadingProviders={loadingProviders}
              onFetchProviderModels={onFetchProviderModels}
              disabled={submitting}
            />

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-border-subtle">
              <button
                type="button"
                disabled={submitting}
                onClick={onClose}
                className="rounded-xl border border-border-strong bg-elevated px-4 py-2 text-xs font-medium text-foreground hover:bg-surface cursor-pointer disabled:opacity-50"
              >
                Cancelar
              </button>
              <button
                type="submit"
                disabled={
                  submitting || !repoRelPath || !title.trim() || !prompt.trim() || !agentId
                }
                className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 cursor-pointer"
              >
                {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
                <span>Crear y lanzar</span>
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
