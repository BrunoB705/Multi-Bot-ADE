"use client";

import { RefreshCw } from "lucide-react";
import { useEffect } from "react";
import {
  AgentProfile,
  CODER_VARIANTS,
  ProviderItem,
  ProviderModelItem,
} from "@/lib/api";

export const VARIANT_LABELS: Record<string, string> = {
  default: "Normal (por defecto)",
  low: "Bajo (rápido)",
  medium: "Medio",
  high: "Alto",
  xhigh: "Muy alto (xhigh)",
  thinking: "Thinking",
};

export const coderModalFieldClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export function getAgentDefaultEffort(agent: AgentProfile | undefined): string {
  const raw = agent?.config_json?.reasoning_effort;
  if (typeof raw === "string" && (CODER_VARIANTS as readonly string[]).includes(raw)) {
    return raw;
  }
  return "default";
}

export function isQaOrReviewer(agent: AgentProfile): boolean {
  const role = String(agent.config_json?.role ?? "").toLowerCase();
  const slug = agent.slug.toLowerCase();
  return (
    role === "qa" ||
    role === "reviewer" ||
    slug === "qa" ||
    slug === "reviewer" ||
    slug.startsWith("qa-") ||
    slug.startsWith("qa_") ||
    slug.startsWith("reviewer-") ||
    slug.startsWith("reviewer_")
  );
}

export interface ProviderModelFieldsProps {
  idPrefix: string;
  cliProviders: ProviderItem[];
  providerId: string;
  onProviderChange: (nextProviderId: string) => void;
  modelId: string;
  onModelChange: (nextModelId: string) => void;
  variant: string;
  onVariantChange: (nextVariant: string) => void;
  modelsByProvider: Record<string, ProviderModelItem[]>;
  loadingProviders: Record<string, boolean>;
  onFetchProviderModels: (providerId: string, force?: boolean) => void;
  disabled?: boolean;
}

export function ProviderModelFields({
  idPrefix,
  cliProviders,
  providerId,
  onProviderChange,
  modelId,
  onModelChange,
  variant,
  onVariantChange,
  modelsByProvider,
  loadingProviders,
  onFetchProviderModels,
  disabled = false,
}: ProviderModelFieldsProps) {
  const models = providerId ? modelsByProvider[providerId] ?? [] : [];
  const isLoading = Boolean(providerId && loadingProviders[providerId]);
  const hasModelInList = models.some((m) => m.id === modelId);

  useEffect(() => {
    if (providerId && !modelId && models.length > 0) {
      onModelChange(models[0].id);
    }
  }, [providerId, modelId, models, onModelChange]);

  return (
    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
      <div className="space-y-1">
        <label
          htmlFor={`${idPrefix}-provider`}
          className="block text-[11px] font-medium text-secondary"
        >
          Proveedor CLI/ACP
        </label>
        <select
          id={`${idPrefix}-provider`}
          disabled={disabled}
          value={providerId}
          onChange={(e) => {
            const nextPid = e.target.value;
            onProviderChange(nextPid);
            const nextModels = nextPid ? modelsByProvider[nextPid] ?? [] : [];
            onModelChange(nextModels[0]?.id ?? "");
            if (nextPid) onFetchProviderModels(nextPid);
          }}
          className={coderModalFieldClass}
        >
          {cliProviders.length === 0 && <option value="">Sin proveedores CLI</option>}
          {cliProviders.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ({p.provider_type})
            </option>
          ))}
        </select>
      </div>

      <div className="space-y-1">
        <div className="flex items-center justify-between">
          <label
            htmlFor={`${idPrefix}-model`}
            className="block text-[11px] font-medium text-secondary"
          >
            Modelo
          </label>
          {providerId && (
            <button
              type="button"
              disabled={disabled || isLoading}
              onClick={() => onFetchProviderModels(providerId, true)}
              title="Recargar modelos del proveedor"
              className="inline-flex items-center gap-1 text-[10px] text-muted hover:text-foreground disabled:opacity-40 cursor-pointer"
            >
              <RefreshCw
                className={`h-3 w-3 ${isLoading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>Actualizar</span>
            </button>
          )}
        </div>
        {models.length > 0 ? (
          <select
            id={`${idPrefix}-model`}
            disabled={disabled}
            value={modelId}
            onChange={(e) => onModelChange(e.target.value)}
            className={coderModalFieldClass}
          >
            {!hasModelInList && modelId && (
              <option value={modelId}>{modelId} (actual)</option>
            )}
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.id}
              </option>
            ))}
          </select>
        ) : (
          <input
            id={`${idPrefix}-model`}
            disabled={disabled}
            value={modelId}
            onChange={(e) => onModelChange(e.target.value)}
            placeholder="Ej. claude-sonnet-4-5"
            className={coderModalFieldClass}
          />
        )}
      </div>

      <div className="space-y-1">
        <label
          htmlFor={`${idPrefix}-variant`}
          className="block text-[11px] font-medium text-secondary"
        >
          Variante / Esfuerzo
        </label>
        <select
          id={`${idPrefix}-variant`}
          disabled={disabled}
          value={variant}
          onChange={(e) => onVariantChange(e.target.value)}
          className={coderModalFieldClass}
        >
          {CODER_VARIANTS.map((v) => (
            <option key={v} value={v}>
              {VARIANT_LABELS[v] ?? v}
            </option>
          ))}
        </select>
      </div>
    </div>
  );
}
