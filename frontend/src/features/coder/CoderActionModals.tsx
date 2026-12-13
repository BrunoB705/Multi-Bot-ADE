"use client";

import {
  AlertTriangle,
  ArrowRight,
  Check,
  Copy,
  GitBranch,
  Loader2,
  X,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import {
  AgentProfile,
  CodingTaskHandoffRequestBody,
  CodingTaskItem,
  ProviderItem,
  ProviderModelItem,
  PublishBranchRequestBody,
  PublishBranchResponse,
} from "@/lib/api";
import {
  coderModalFieldClass,
  getAgentDefaultEffort,
  isQaOrReviewer,
  ProviderModelFields,
} from "./coderModalShared";

export interface HandoffTaskModalProps {
  open: boolean;
  onClose: () => void;
  task: CodingTaskItem | null;
  cliAgents: AgentProfile[];
  cliProviders: ProviderItem[];
  modelsByProvider: Record<string, ProviderModelItem[]>;
  loadingProviders: Record<string, boolean>;
  onFetchProviderModels: (providerId: string, force?: boolean) => void;
  onSubmit: (body: CodingTaskHandoffRequestBody) => Promise<void>;
}

export function HandoffTaskModal({
  open,
  onClose,
  task,
  cliAgents,
  cliProviders,
  modelsByProvider,
  loadingProviders,
  onFetchProviderModels,
  onSubmit,
}: HandoffTaskModalProps) {
  const [targetAgentId, setTargetAgentId] = useState("");
  const [providerId, setProviderId] = useState("");
  const [modelId, setModelId] = useState("");
  const [variant, setVariant] = useState("default");
  const [instruction, setInstruction] = useState("");
  const [editedPrompt, setEditedPrompt] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const wasOpenRef = useRef(false);

  const suggestPromptFor = (agent: AgentProfile | undefined) => {
    if (agent && isQaOrReviewer(agent)) {
      return "Revisá y testeá los cambios de esta rama. Verificá casos borde, corré la suite de tests y reportá cualquier problema encontrado.";
    }
    return "Revisá y continuá el trabajo sobre esta rama a partir de los cambios actuales en el sandbox.";
  };

  useEffect(() => {
    const isVisible = open && Boolean(task);
    const justOpened = isVisible && !wasOpenRef.current;
    wasOpenRef.current = isVisible;
    if (!justOpened || !task) return;
    const preferred =
      cliAgents.find((a) => a.id !== task.current_agent_id && isQaOrReviewer(a)) ??
      cliAgents.find((a) => a.id !== task.current_agent_id) ??
      cliAgents[0];
    const nextPid = preferred?.provider_connection_id ?? cliProviders[0]?.id ?? "";
    setTargetAgentId(preferred?.id ?? "");
    setProviderId(nextPid);
    setModelId(preferred?.model_id ?? "");
    setVariant(getAgentDefaultEffort(preferred));
    setInstruction(suggestPromptFor(preferred));
    setEditedPrompt(false);
    setLocalError(null);
    if (nextPid) onFetchProviderModels(nextPid);
  }, [open, task, cliAgents, cliProviders, onFetchProviderModels]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, submitting, onClose]);

  if (!open || !task) return null;

  function handleTargetAgentChange(nextId: string) {
    setTargetAgentId(nextId);
    const ag = cliAgents.find((a) => a.id === nextId);
    if (!ag) return;
    const nextPid = ag.provider_connection_id ?? providerId;
    setProviderId(nextPid);
    setModelId(ag.model_id || "");
    setVariant(getAgentDefaultEffort(ag));
    if (!editedPrompt) {
      setInstruction(suggestPromptFor(ag));
    }
    if (nextPid) onFetchProviderModels(nextPid);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!targetAgentId || !instruction.trim()) return;
    setSubmitting(true);
    setLocalError(null);
    try {
      await onSubmit({
        target_agent_id: targetAgentId,
        instruction: instruction.trim(),
        provider_connection_id: providerId || null,
        model_id: modelId.trim() || null,
        reasoning_effort: variant || "default",
      });
      onClose();
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "No se pudo pasar la posta");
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
        aria-labelledby="coder-handoff-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg rounded-2xl border border-border-strong bg-surface p-5 shadow-2xl space-y-4 text-foreground"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-amber-500/15 text-amber-500">
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <h2 id="coder-handoff-title" className="text-sm font-semibold text-foreground">
                Pasar la posta a otro agente
              </h2>
              <p className="text-[11px] text-muted">
                El nuevo agente arranca con sesión limpia sobre la misma rama{" "}
                <code className="font-mono text-foreground">{task.branch_name}</code>.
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
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-xs text-secondary">
            No hay agentes CLI/ACP habilitados disponibles para recibir la posta.
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3.5">
            {localError && (
              <div className="rounded-xl border border-danger/40 bg-danger/10 p-3 text-xs text-danger">
                {localError}
              </div>
            )}

            <div className="space-y-1">
              <label htmlFor="handoff-agent" className="block text-[11px] font-medium text-secondary">
                Agente destino (CLI/ACP)
              </label>
              <select
                id="handoff-agent"
                required
                disabled={submitting}
                value={targetAgentId}
                onChange={(e) => handleTargetAgentChange(e.target.value)}
                className={coderModalFieldClass}
              >
                {cliAgents.map((a) => (
                  <option key={a.id} value={a.id}>
                    @{a.slug} — {a.name}
                    {a.id === task.current_agent_id ? " (actual)" : ""}
                  </option>
                ))}
              </select>
            </div>

            <ProviderModelFields
              idPrefix="handoff"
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

            <div className="space-y-1">
              <label htmlFor="handoff-prompt" className="block text-[11px] font-medium text-secondary">
                Instrucción de posta
              </label>
              <textarea
                id="handoff-prompt"
                required
                rows={3}
                disabled={submitting}
                value={instruction}
                onChange={(e) => {
                  setInstruction(e.target.value);
                  setEditedPrompt(true);
                }}
                className={`${coderModalFieldClass} resize-y`}
              />
            </div>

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
                disabled={submitting || !targetAgentId || !instruction.trim()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50 cursor-pointer"
              >
                {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
                <span>Pasar posta</span>
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

export interface PublishBranchModalProps {
  open: boolean;
  onClose: () => void;
  task: CodingTaskItem | null;
  onPublish: (body: PublishBranchRequestBody) => Promise<PublishBranchResponse>;
}

export function PublishBranchModal({
  open,
  onClose,
  task,
  onPublish,
}: PublishBranchModalProps) {
  const [branchName, setBranchName] = useState("");
  const [commitMessage, setCommitMessage] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [collision, setCollision] = useState<PublishBranchResponse | null>(null);
  const [published, setPublished] = useState<PublishBranchResponse | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    const isVisible = open && Boolean(task);
    const justOpened = isVisible && !wasOpenRef.current;
    wasOpenRef.current = isVisible;
    if (!justOpened || !task) return;
    setBranchName(task.branch_name);
    setCommitMessage(`Cambios de Modo Coder: ${task.title}`);
    setCollision(null);
    setPublished(null);
    setLocalError(null);
    setCopied(false);
  }, [open, task]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, submitting, onClose]);

  if (!open || !task) return null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!branchName.trim()) return;
    setSubmitting(true);
    setCollision(null);
    setLocalError(null);
    try {
      const res = await onPublish({
        branch_name: branchName.trim(),
        commit_message: commitMessage.trim() || undefined,
      });
      if (res.status === "collision") {
        setCollision(res);
      } else {
        setPublished(res);
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "No se pudo publicar la rama");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCopyCheckout() {
    if (!published) return;
    try {
      await navigator.clipboard.writeText(`git checkout ${published.branch_name}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignorar si clipboard no está disponible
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
        aria-labelledby="coder-publish-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg rounded-2xl border border-border-strong bg-surface p-5 shadow-2xl space-y-4 text-foreground"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-500">
              <GitBranch className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <h2 id="coder-publish-title" className="text-sm font-semibold text-foreground">
                Publicar rama en tu repo local
              </h2>
              <p className="text-[11px] text-muted">
                Solo crea o actualiza una rama dedicada en <strong>{task.repo_name}</strong>, sin
                tocar <code className="font-mono">{task.base_branch}</code> ni tu working tree.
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

        {published ? (
          <div className="space-y-3.5">
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3.5 space-y-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-emerald-600 dark:text-emerald-400">
                <Check className="h-4 w-4" aria-hidden="true" />
                <span>Rama publicada correctamente en tu repositorio local</span>
              </div>
              <p className="text-xs text-secondary">
                Rama:{" "}
                <code className="font-mono font-semibold text-foreground">
                  {published.branch_name}
                </code>
                {published.commit_sha && (
                  <>
                    {" "}· commit{" "}
                    <code className="font-mono">{published.commit_sha.slice(0, 7)}</code>
                  </>
                )}
              </p>
              <div className="flex items-center justify-between gap-2 rounded-lg border border-border-strong bg-elevated px-3 py-2">
                <code className="font-mono text-xs text-foreground truncate">
                  git checkout {published.branch_name}
                </code>
                <button
                  type="button"
                  onClick={() => void handleCopyCheckout()}
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-elevated cursor-pointer"
                >
                  {copied ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
                      <span>Copiado</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Copiar</span>
                    </>
                  )}
                </button>
              </div>
            </div>
            <p className="text-[11px] text-muted">
              El sandbox sigue vivo por si querés pedir ajustes adicionales o volver a publicar.
            </p>
            <div className="flex justify-end pt-1">
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover cursor-pointer"
              >
                Listo
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3.5">
            {collision && (
              <div className="rounded-xl border border-amber-500/45 bg-amber-500/12 p-3 space-y-2">
                <div className="flex items-start gap-2 text-xs text-foreground">
                  <AlertTriangle
                    className="h-4 w-4 text-amber-500 shrink-0 mt-0.5"
                    aria-hidden="true"
                  />
                  <div className="space-y-1">
                    <p className="font-semibold">Colisión de rama detectada</p>
                    <p className="text-secondary">
                      {collision.detail ||
                        collision.reason ||
                        `La rama '${collision.branch_name}' ya existe en tu repo local o divergió.`}
                    </p>
                  </div>
                </div>
                {collision.suggested_branch_name && (
                  <button
                    type="button"
                    onClick={() => {
                      setBranchName(collision.suggested_branch_name ?? branchName);
                      setCollision(null);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/50 bg-amber-500/20 px-3 py-1.5 text-xs font-semibold text-foreground hover:bg-amber-500/30 cursor-pointer"
                  >
                    <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Usar sugerida: {collision.suggested_branch_name}</span>
                  </button>
                )}
              </div>
            )}

            {localError && (
              <div className="rounded-xl border border-danger/40 bg-danger/10 p-3 text-xs text-danger">
                {localError}
              </div>
            )}

            <div className="space-y-1">
              <label
                htmlFor="publish-branch-name"
                className="block text-[11px] font-medium text-secondary"
              >
                Nombre de la rama
              </label>
              <input
                id="publish-branch-name"
                required
                disabled={submitting}
                value={branchName}
                onChange={(e) => setBranchName(e.target.value)}
                placeholder="ade/mi-tarea"
                className={`${coderModalFieldClass} font-mono`}
              />
            </div>

            <div className="space-y-1">
              <label
                htmlFor="publish-commit-msg"
                className="block text-[11px] font-medium text-secondary"
              >
                Mensaje de commit
              </label>
              <input
                id="publish-commit-msg"
                disabled={submitting}
                value={commitMessage}
                onChange={(e) => setCommitMessage(e.target.value)}
                placeholder="Resumen de los cambios"
                className={coderModalFieldClass}
              />
            </div>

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
                disabled={submitting || !branchName.trim()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
              >
                {submitting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>Publicar rama</span>
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
