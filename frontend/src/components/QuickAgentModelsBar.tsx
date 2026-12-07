"use client";

import { Check, Cpu, RefreshCw, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { AgentProfile, apiFetch, ProviderItem, ProviderModelItem } from "@/lib/api";

interface QuickAgentModelsBarProps {
  projectId: string;
  participants: AgentProfile[];
  providers: ProviderItem[];
  onAgentUpdated: (updated: AgentProfile) => void;
  onClose: () => void;
  onError: (msg: string | null) => void;
}

export function QuickAgentModelsBar({
  projectId,
  participants,
  providers,
  onAgentUpdated,
  onClose,
  onError,
}: QuickAgentModelsBarProps) {
  const [modelsByProvider, setModelsByProvider] = useState<Record<string, ProviderModelItem[]>>({});
  const [loadingProviders, setLoadingProviders] = useState<Record<string, boolean>>({});
  const [savingAgentId, setSavingAgentId] = useState<string | null>(null);
  const [savedAgentId, setSavedAgentId] = useState<string | null>(null);
  const [customModelDrafts, setCustomModelDrafts] = useState<Record<string, string>>({});

  const fetchProviderModels = useCallback(
    async (providerId: string, force = false) => {
      if (!providerId) return;
      if (!force && modelsByProvider[providerId] !== undefined) return;
      setLoadingProviders((prev) => ({ ...prev, [providerId]: true }));
      try {
        const list = await apiFetch<ProviderModelItem[]>(
          `/api/v1/projects/${projectId}/providers/${providerId}/models`
        );
        setModelsByProvider((prev) => ({ ...prev, [providerId]: list }));
      } catch {
        setModelsByProvider((prev) => ({ ...prev, [providerId]: [] }));
      } finally {
        setLoadingProviders((prev) => ({ ...prev, [providerId]: false }));
      }
    },
    [projectId, modelsByProvider]
  );

  useEffect(() => {
    const providerIds = new Set<string>();
    for (const a of participants) {
      if (a.provider_connection_id) providerIds.add(a.provider_connection_id);
    }
    for (const pid of providerIds) {
      void fetchProviderModels(pid);
    }
  }, [participants, fetchProviderModels]);

  async function saveAgentModel(
    agent: AgentProfile,
    nextProviderId: string | null,
    nextModelId: string
  ) {
    const cleanModel = nextModelId.trim();
    if (!cleanModel) return;
    setSavingAgentId(agent.id);
    setSavedAgentId(null);
    onError(null);
    try {
      const updated = await apiFetch<AgentProfile>(
        `/api/v1/projects/${projectId}/agents/${agent.id}`,
        {
          method: "PATCH",
          body: JSON.stringify({
            provider_connection_id: nextProviderId,
            model_id: cleanModel,
          }),
        }
      );
      onAgentUpdated(updated);
      setSavedAgentId(agent.id);
      setTimeout(() => {
        setSavedAgentId((curr) => (curr === agent.id ? null : curr));
      }, 1800);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar el modelo del agente");
    } finally {
      setSavingAgentId(null);
    }
  }

  return (
    <div className="rounded-2xl border border-border-strong bg-elevated p-3 shadow-lg space-y-2.5 max-h-64 overflow-y-auto scrollbar-thin">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-medium text-secondary">
          <Cpu className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>Modelos rápidos por agente en esta sala</span>
          <span className="text-[11px] text-muted hidden sm:inline">
            (ej. Flash para PM/QA, modelo fuerte para Frontend/Backend)
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="inline-flex items-center gap-1 text-xs text-muted hover:text-foreground cursor-pointer"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Cerrar</span>
        </button>
      </div>

      {participants.length === 0 ? (
        <p className="text-xs text-muted">No hay agentes participantes en esta sala.</p>
      ) : (
        <div className="grid gap-2">
          {participants.map((agent) => {
            const currentProvId = agent.provider_connection_id ?? "";
            const currentProv = providers.find((p) => p.id === currentProvId);
            const isCli =
              currentProv?.provider_type === "opencode_cli" ||
              currentProv?.provider_type === "gemini_acp" ||
              currentProv?.provider_type === "antigravity_acp";
            const modelList = currentProvId ? modelsByProvider[currentProvId] ?? [] : [];
            const isLoading = Boolean(currentProvId && loadingProviders[currentProvId]);
            const isSaving = savingAgentId === agent.id;
            const isSaved = savedAgentId === agent.id;
            const hasModelInList = modelList.some((m) => m.id === agent.model_id);
            const draftVal = customModelDrafts[agent.id] ?? agent.model_id;

            return (
              <div
                key={agent.id}
                className="flex flex-wrap items-center gap-2 rounded-xl border border-border-subtle bg-elevated/50 px-2.5 py-2"
              >
                <div className="flex items-center gap-1.5 min-w-[120px]">
                  <BotAvatar
                    slug={agent.slug}
                    name={agent.name}
                    color={agent.avatar_color}
                    shape={agent.avatar_shape}
                    status={agent.observable_status}
                    size="xs"
                  />
                  <span className="text-xs font-semibold text-foreground">@{agent.slug}</span>
                  {isCli && (
                    <span className="rounded bg-accent/15 px-1.5 py-0.5 text-[10px] font-semibold text-accent">
                      CLI
                    </span>
                  )}
                </div>

                <select
                  aria-label={`Proveedor de @${agent.slug}`}
                  disabled={isSaving}
                  value={currentProvId}
                  onChange={(e) => {
                    const nextPid = e.target.value || null;
                    if (nextPid) {
                      void fetchProviderModels(nextPid);
                    }
                    void saveAgentModel(agent, nextPid, agent.model_id);
                  }}
                  className="rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs text-foreground focus:border-accent"
                >
                  <option value="">Mock / Sin proveedor</option>
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.provider_type})
                    </option>
                  ))}
                </select>

                {modelList.length > 0 ? (
                  <select
                    aria-label={`Modelo de @${agent.slug}`}
                    disabled={isSaving}
                    value={agent.model_id}
                    onChange={(e) => {
                      const nextModel = e.target.value;
                      setCustomModelDrafts((prev) => ({ ...prev, [agent.id]: nextModel }));
                      void saveAgentModel(agent, currentProvId || null, nextModel);
                    }}
                    className="flex-1 min-w-[180px] rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs text-foreground focus:border-accent"
                  >
                    {!hasModelInList && agent.model_id && (
                      <option value={agent.model_id}>{agent.model_id} (actual)</option>
                    )}
                    {modelList.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.id}
                      </option>
                    ))}
                  </select>
                ) : (
                  <div className="flex flex-1 min-w-[180px] items-center gap-1.5">
                    <input
                      aria-label={`ID de modelo de @${agent.slug}`}
                      disabled={isSaving}
                      value={draftVal}
                      onChange={(e) =>
                        setCustomModelDrafts((prev) => ({ ...prev, [agent.id]: e.target.value }))
                      }
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          void saveAgentModel(agent, currentProvId || null, draftVal);
                        }
                      }}
                      placeholder="Ej. mimo-v2.6-flash"
                      className="flex-1 rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs text-foreground placeholder:text-muted focus:border-accent"
                    />
                    {draftVal.trim() !== agent.model_id && (
                      <button
                        type="button"
                        disabled={isSaving || !draftVal.trim()}
                        onClick={() =>
                          void saveAgentModel(agent, currentProvId || null, draftVal)
                        }
                        className="rounded-lg bg-accent px-2 py-1 text-[11px] font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
                      >
                        Aplicar
                      </button>
                    )}
                  </div>
                )}

                {currentProvId && (
                  <button
                    type="button"
                    disabled={isLoading}
                    title="Recargar catálogo de modelos"
                    onClick={() => void fetchProviderModels(currentProvId, true)}
                    className="rounded-lg border border-border-strong bg-surface p-1 text-muted hover:text-foreground disabled:opacity-40 cursor-pointer"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${isLoading ? "animate-spin" : ""}`}
                      aria-hidden="true"
                    />
                  </button>
                )}

                {isSaving && <span className="text-[11px] text-muted">Guardando...</span>}
                {isSaved && (
                  <span className="inline-flex items-center gap-0.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                    <Check className="h-3 w-3" aria-hidden="true" />
                    Guardado
                  </span>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
