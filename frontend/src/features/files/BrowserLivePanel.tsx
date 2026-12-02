"use client";

import { ExternalLink, Globe, RefreshCw, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { apiFetch, BrowserLiveState } from "@/lib/api";

interface BrowserLivePanelProps {
  projectId: string;
  compact?: boolean;
  onError: (msg: string | null) => void;
}

export function BrowserLivePanel({
  projectId,
  compact = false,
  onError,
}: BrowserLivePanelProps) {
  const [state, setState] = useState<BrowserLiveState | null>(null);
  const [loading, setLoading] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(false);

  const loadState = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiFetch<BrowserLiveState>(
        `/api/v1/projects/${projectId}/browser/state`
      );
      setState(res);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo consultar el navegador");
    } finally {
      setLoading(false);
    }
  }, [projectId, onError]);

  useEffect(() => {
    void loadState();
  }, [loadState]);

  useEffect(() => {
    if (!autoRefresh) return;
    const id = setInterval(() => {
      void loadState();
    }, 4000);
    return () => clearInterval(id);
  }, [autoRefresh, loadState]);

  async function handleReset() {
    setResetting(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/browser/reset`, { method: "POST" });
      await loadState();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo reiniciar el navegador");
    } finally {
      setResetting(false);
    }
  }

  return (
    <div
      className={`flex-1 overflow-y-auto scrollbar-thin ${
        compact ? "p-3.5 space-y-3" : "p-4 sm:p-6 space-y-4"
      }`}
    >
      <div className="rounded-2xl border border-border-subtle bg-surface p-3.5 shadow-xs space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <Globe className="h-4 w-4 text-accent shrink-0" aria-hidden="true" />
            <span className="text-xs font-semibold text-foreground truncate">
              {state?.server_name ? `MCP: ${state.server_name}` : "Browser en Vivo (Playwright)"}
            </span>
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                state?.connected
                  ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                  : "bg-surface border border-border-subtle text-muted"
              }`}
            >
              {state?.connected ? "Conectado" : "Sin sesión"}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <label className="inline-flex items-center gap-1 text-[11px] text-secondary cursor-pointer mr-1">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={(e) => setAutoRefresh(e.target.checked)}
              />
              <span>Auto (4s)</span>
            </label>
            <button
              type="button"
              disabled={loading}
              onClick={() => void loadState()}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-canvas disabled:opacity-50 cursor-pointer"
            >
              <RefreshCw
                className={`h-3 w-3 ${loading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>Actualizar</span>
            </button>
            <button
              type="button"
              disabled={resetting || !state?.connected}
              onClick={() => void handleReset()}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-[11px] font-medium text-secondary hover:text-red-500 disabled:opacity-40 cursor-pointer"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              <span>Reiniciar</span>
            </button>
          </div>
        </div>

        {state?.url && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-1.5 text-xs">
            <div className="min-w-0">
              {state.title && (
                <p className="font-medium text-foreground truncate">{state.title}</p>
              )}
              <p className="font-mono text-[11px] text-muted truncate">{state.url}</p>
            </div>
            <a
              href={state.url}
              target="_blank"
              rel="noopener noreferrer"
              title="Abrir URL en nueva pestaña"
              className="rounded-lg p-1 text-muted hover:text-accent shrink-0"
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          </div>
        )}

        {state?.error && (
          <p className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
            {state.error}
          </p>
        )}

        {state?.screenshot_base64 ? (
          <div className="overflow-hidden rounded-xl border border-border-subtle bg-black/80">
            <img
              src={`data:${state.screenshot_mime || "image/png"};base64,${state.screenshot_base64}`}
              alt={state.title || "Captura actual del navegador"}
              className="w-full h-auto object-contain max-h-[420px]"
            />
          </div>
        ) : (
          <p className="text-xs text-muted">
            {state?.connected
              ? "La sesión está activa pero todavía no devolvió captura visual."
              : "Habilitá el servidor MCP Playwright y pedile a un bot (ej. @monitor) que navegue a una URL."}
          </p>
        )}

        {state?.snapshot_excerpt && (
          <details className="rounded-xl border border-border-subtle bg-elevated p-2.5 text-xs">
            <summary className="cursor-pointer font-medium text-secondary">
              Ver árbol / snapshot accesible
            </summary>
            <pre className="mt-2 max-h-48 overflow-auto font-mono text-[11px] text-muted whitespace-pre-wrap">
              {state.snapshot_excerpt}
            </pre>
          </details>
        )}
      </div>
    </div>
  );
}
