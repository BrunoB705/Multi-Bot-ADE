"use client";

import {
  FolderGit2,
  GitBranch,
  Loader2,
  PanelRight,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  X,
  Zap,
} from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { CoderRepoConfigUpsertRequestBody, LocalRepoItem } from "@/lib/api";

interface CoderTopBarProps {
  hostConfigured: boolean | null;
  repos: LocalRepoItem[];
  loadingRepos: boolean;
  selectedRepoRelPath: string;
  onSelectRepo: (relPath: string) => void;
  onRefreshRepos: () => Promise<void>;
  onSaveRepoConfig: (body: CoderRepoConfigUpsertRequestBody) => Promise<void>;
  counters: { running: number; ready: number; inQa: number };
  rightCollapsed: boolean;
  onExpandRight: () => void;
  onOpenLocalGit: () => void;
  onNewTask: () => void;
}

export function CoderTopBar({
  hostConfigured,
  repos,
  loadingRepos,
  selectedRepoRelPath,
  onSelectRepo,
  onRefreshRepos,
  onSaveRepoConfig,
  counters,
  rightCollapsed,
  onExpandRight,
  onOpenLocalGit,
  onNewTask,
}: CoderTopBarProps) {
  const activeRepo = repos.find((r) => r.rel_path === selectedRepoRelPath) ?? null;
  const [showRepoConfig, setShowRepoConfig] = useState(false);
  const [cfgBaseBranch, setCfgBaseBranch] = useState("main");
  const [cfgSetupCmd, setCfgSetupCmd] = useState("");
  const [cfgTestCmd, setCfgTestCmd] = useState("");
  const [cfgAutoBootstrap, setCfgAutoBootstrap] = useState(true);
  const [savingRepoCfg, setSavingRepoCfg] = useState(false);

  useEffect(() => {
    if (!activeRepo || !showRepoConfig) return;
    setCfgBaseBranch(activeRepo.default_base_branch || activeRepo.current_branch || "main");
    setCfgSetupCmd(activeRepo.setup_command ?? "");
    setCfgTestCmd(activeRepo.test_command ?? "");
    setCfgAutoBootstrap(activeRepo.auto_bootstrap);
  }, [activeRepo, showRepoConfig]);

  async function handleSubmitRepoCfg(e: FormEvent) {
    e.preventDefault();
    if (!activeRepo) return;
    setSavingRepoCfg(true);
    try {
      await onSaveRepoConfig({
        repo_rel_path: activeRepo.rel_path,
        default_base_branch: cfgBaseBranch.trim() || "main",
        setup_command: cfgSetupCmd.trim() || null,
        test_command: cfgTestCmd.trim() || null,
        copy_untracked_globs: activeRepo.copy_untracked_globs,
        auto_bootstrap: cfgAutoBootstrap,
      });
      setShowRepoConfig(false);
    } catch {
      // Error ya reportado por onSaveRepoConfig vía onError
    } finally {
      setSavingRepoCfg(false);
    }
  }

  return (
    <header className="relative flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle bg-surface px-4 py-2.5 shrink-0">
      <div className="flex flex-wrap items-center gap-2.5 min-w-0">
        <div className="inline-flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <Zap className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Modo Coder</span>
        </div>

        {hostConfigured && (
          <div className="flex items-center gap-1.5">
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-input px-2.5 py-1">
              <FolderGit2 className="h-3.5 w-3.5 text-accent shrink-0" aria-hidden="true" />
              <select
                aria-label="Repositorio local activo"
                value={selectedRepoRelPath}
                onChange={(e) => {
                  onSelectRepo(e.target.value);
                  setShowRepoConfig(false);
                }}
                className="bg-transparent text-xs font-medium text-foreground focus:outline-none max-w-[220px]"
              >
                <option value="">Todos los repos ({repos.length})</option>
                {repos.map((r) => (
                  <option key={r.rel_path} value={r.rel_path}>
                    {r.name} ({r.current_branch})
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              disabled={loadingRepos}
              onClick={() => void onRefreshRepos()}
              title="Refrescar lista de repositorios locales"
              aria-label="Refrescar repositorios"
              className="rounded-xl border border-border-strong bg-elevated p-1.5 text-muted hover:text-foreground disabled:opacity-40 cursor-pointer"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loadingRepos ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
            </button>

            {activeRepo && (
              <>
                <button
                  type="button"
                  onClick={onOpenLocalGit}
                  title="Ver estado, ramas, checkout, merge y pull de este repositorio local"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-medium text-foreground hover:border-accent cursor-pointer"
                >
                  <GitBranch className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
                  <span>Git local</span>
                  {!activeRepo.is_clean && (
                    <span
                      className="h-1.5 w-1.5 rounded-full bg-amber-400"
                      title="Hay cambios locales sin guardar"
                    />
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => setShowRepoConfig((v) => !v)}
                  title="Configurar comandos de setup y tests del repo"
                  aria-label="Configurar repositorio"
                  className={`rounded-xl border p-1.5 transition-colors cursor-pointer ${
                    showRepoConfig
                      ? "border-accent bg-accent/15 text-accent"
                      : "border-border-strong bg-elevated text-muted hover:text-foreground"
                  }`}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </>
            )}
          </div>
        )}

        {hostConfigured && (
          <div className="hidden md:flex items-center gap-2 text-[11px] text-muted">
            <span>● {counters.running} corriendo</span>
            <span>·</span>
            <span>
              ✓ {counters.ready} {counters.ready === 1 ? "lista" : "listas"}
            </span>
            {counters.inQa > 0 && (
              <>
                <span>·</span>
                <span>◉ {counters.inQa} en QA</span>
              </>
            )}
          </div>
        )}
      </div>

      <div className="flex items-center gap-2">
        {rightCollapsed && hostConfigured && (
          <button
            type="button"
            onClick={onExpandRight}
            title="Mostrar panel de Diff, Tests e Historial"
            className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-medium text-secondary hover:text-foreground cursor-pointer"
          >
            <PanelRight className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">Diff / Tests</span>
          </button>
        )}

        <button
          type="button"
          disabled={!hostConfigured || repos.length === 0}
          onClick={onNewTask}
          className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3.5 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Nueva tarea</span>
        </button>
      </div>

      {showRepoConfig && activeRepo && (
        <div className="absolute left-4 top-full z-30 mt-1.5 w-full max-w-md rounded-2xl border border-border-strong bg-surface p-4 shadow-2xl space-y-3">
          <div className="flex items-center justify-between">
            <div className="text-xs font-semibold text-foreground">
              Configuración de {activeRepo.name}
            </div>
            <button
              type="button"
              aria-label="Cerrar configuración"
              onClick={() => setShowRepoConfig(false)}
              className="rounded-lg p-1 text-muted hover:text-foreground cursor-pointer"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
          <form onSubmit={handleSubmitRepoCfg} className="space-y-2.5 text-xs">
            <div className="space-y-1">
              <label className="block text-[11px] text-secondary">Rama base por defecto</label>
              <input
                value={cfgBaseBranch}
                onChange={(e) => setCfgBaseBranch(e.target.value)}
                className="w-full rounded-xl border border-border-strong bg-input px-2.5 py-1.5 font-mono text-xs text-foreground focus:border-accent"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-[11px] text-secondary">
                Comando de setup (bootstrap)
              </label>
              <input
                value={cfgSetupCmd}
                onChange={(e) => setCfgSetupCmd(e.target.value)}
                placeholder={activeRepo.detected_setup_command || "Ej. uv sync o pnpm install"}
                className="w-full rounded-xl border border-border-strong bg-input px-2.5 py-1.5 font-mono text-xs text-foreground placeholder:text-muted focus:border-accent"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-[11px] text-secondary">
                Comando de tests por defecto
              </label>
              <input
                value={cfgTestCmd}
                onChange={(e) => setCfgTestCmd(e.target.value)}
                placeholder={activeRepo.detected_test_command || "Ej. uv run pytest o pnpm test"}
                className="w-full rounded-xl border border-border-strong bg-input px-2.5 py-1.5 font-mono text-xs text-foreground placeholder:text-muted focus:border-accent"
              />
            </div>
            <label className="inline-flex items-center gap-2 text-[11px] text-secondary cursor-pointer">
              <input
                type="checkbox"
                checked={cfgAutoBootstrap}
                onChange={(e) => setCfgAutoBootstrap(e.target.checked)}
                className="rounded border-border-strong accent-accent"
              />
              <span>Instalar dependencias automáticamente al preparar cada sandbox</span>
            </label>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setShowRepoConfig(false)}
                className="rounded-xl border border-border-strong bg-elevated px-3 py-1.5 text-xs text-foreground cursor-pointer"
              >
                Cancelar
              </button>
              <button
                type="submit"
                disabled={savingRepoCfg}
                className="inline-flex items-center gap-1 rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 cursor-pointer"
              >
                {savingRepoCfg && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
                <span>Guardar</span>
              </button>
            </div>
          </form>
        </div>
      )}
    </header>
  );
}

export function CoderEmptyReposState({
  kind,
  loading,
  onRetry,
}: {
  kind: "unconfigured" | "no_repos";
  loading: boolean;
  onRetry: () => Promise<void>;
}) {
  if (kind === "unconfigured") {
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <div className="max-w-lg rounded-2xl border border-border-strong bg-surface p-6 shadow-sm space-y-4">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-accent/15 text-accent">
              <FolderGit2 className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <h2 className="text-sm font-semibold text-foreground">
                Configurá tu carpeta de proyectos locales
              </h2>
              <p className="text-xs text-muted">
                Modo Coder necesita la variable{" "}
                <code className="font-mono">ADE_HOST_PROJECTS_DIR</code> para detectar tus
                repositorios Git y crear sandboxes aislados.
              </p>
            </div>
          </div>

          <div className="space-y-2 rounded-xl border border-border-subtle bg-elevated/70 p-3.5 text-xs text-secondary leading-relaxed">
            <p>
              <strong className="text-foreground">En Docker:</strong> definí{" "}
              <code className="font-mono text-foreground">ADE_HOST_PROJECTS_DIR</code> en tu{" "}
              <code className="font-mono">.env</code> (se monta en{" "}
              <code className="font-mono text-foreground">/host_projects</code> dentro de{" "}
              <code className="font-mono">api</code> y <code className="font-mono">worker</code>) y
              reiniciá con <code className="font-mono">docker compose up -d</code>.
            </p>
            <p>
              <strong className="text-foreground">En Windows nativo:</strong> configurá{" "}
              <code className="font-mono text-foreground">ADE_HOST_PROJECTS_DIR</code> con la ruta
              directa a tu carpeta de proyectos (ej.{" "}
              <code className="font-mono text-foreground">C:\Users\tu-usuario\Documents\GitHub</code>
              ) antes de iniciar el backend.
            </p>
          </div>

          <div className="flex justify-end">
            <button
              type="button"
              disabled={loading}
              onClick={() => void onRetry()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover cursor-pointer"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>Reintentar detección</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-1 items-center justify-center p-6">
      <div className="max-w-md rounded-2xl border border-border-strong bg-surface p-6 text-center space-y-3">
        <FolderGit2 className="mx-auto h-8 w-8 text-muted" aria-hidden="true" />
        <h2 className="text-sm font-semibold text-foreground">
          No se encontraron repositorios Git locales
        </h2>
        <p className="text-xs text-muted leading-relaxed">
          Verificá que la carpeta configurada en{" "}
          <code className="font-mono">ADE_HOST_PROJECTS_DIR</code> contenga al menos un directorio
          con <code className="font-mono">.git</code>.
        </p>
        <button
          type="button"
          disabled={loading}
          onClick={() => void onRetry()}
          className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-elevated px-3.5 py-1.5 text-xs font-medium text-foreground hover:bg-surface cursor-pointer"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>Refrescar repos</span>
        </button>
      </div>
    </div>
  );
}
