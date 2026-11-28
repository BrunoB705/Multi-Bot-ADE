"use client";

import { Bot, X } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { AVATAR_SWATCHES } from "@/lib/agentColors";
import {
  AgentPresetItem,
  AgentProfile,
  apiFetch,
  ProviderItem,
  ProviderModelItem,
} from "@/lib/api";

interface CreateBotModalProps {
  open: boolean;
  projectId: string | null;
  agentPresets: AgentPresetItem[];
  providers: ProviderItem[];
  existingAgentCount: number;
  onClose: () => void;
  onCreated: (agent: AgentProfile) => Promise<void> | void;
  onError: (msg: string | null) => void;
}

const inputBase =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export function CreateBotModal({
  open,
  projectId,
  agentPresets,
  providers,
  existingAgentCount,
  onClose,
  onCreated,
  onError,
}: CreateBotModalProps) {
  const [selectedPresetSlug, setSelectedPresetSlug] = useState("");
  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [avatarColor, setAvatarColor] = useState(
    AVATAR_SWATCHES[existingAgentCount % AVATAR_SWATCHES.length].hex
  );
  const [providerId, setProviderId] = useState("");
  const [modelId, setModelId] = useState("");
  const [models, setModels] = useState<ProviderModelItem[]>([]);
  const [sendOpencodeSession, setSendOpencodeSession] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setAvatarColor(AVATAR_SWATCHES[existingAgentCount % AVATAR_SWATCHES.length].hex);
  }, [open, existingAgentCount]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open || !projectId) return null;

  function handleSelectPreset(nextSlug: string) {
    setSelectedPresetSlug(nextSlug);
    if (!nextSlug) {
      setDescription("");
      setInstructions("");
      return;
    }
    const preset = agentPresets.find((p) => p.slug === nextSlug);
    if (!preset) return;
    setSlug(preset.slug);
    setName(preset.name);
    setDescription(preset.description);
    setInstructions(preset.system_instructions);
  }

  function handleSelectProvider(pid: string) {
    setProviderId(pid);
    if (!pid || !projectId) {
      setModels([]);
      return;
    }
    void apiFetch<ProviderModelItem[]>(
      `/api/v1/projects/${projectId}/providers/${pid}/models`
    )
      .then((list) => {
        setModels(list);
        if (list[0]) setModelId(list[0].id);
      })
      .catch(() => setModels([]));
  }

  function resetForm() {
    setSelectedPresetSlug("");
    setSlug("");
    setName("");
    setDescription("");
    setInstructions("");
    setProviderId("");
    setModelId("");
    setModels([]);
    setSendOpencodeSession(true);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!projectId || !slug.trim() || !name.trim()) return;
    onError(null);
    setSubmitting(true);
    try {
      const created = await apiFetch<AgentProfile>(
        `/api/v1/projects/${projectId}/agents`,
        {
          method: "POST",
          body: JSON.stringify({
            slug: slug.trim().toLowerCase(),
            name: name.trim(),
            description: description.trim(),
            avatar_color: avatarColor,
            system_instructions: instructions,
            provider_connection_id: providerId || null,
            model_id: modelId.trim() || "mock-default",
            config_json: { send_opencode_session: sendOpencodeSession },
            grant_default_tools: true,
          }),
        }
      );
      resetForm();
      await onCreated(created);
      onClose();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear el agente");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      data-dialog-overlay="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="create-bot-modal-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg max-h-[90vh] overflow-y-auto scrollbar-thin rounded-2xl border border-border-strong bg-elevated p-5 shadow-2xl space-y-4 text-foreground"
      >
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <BotAvatar
              slug={slug || "bot"}
              name={name || "Nuevo bot"}
              color={avatarColor}
              size="lg"
            />
            <div className="min-w-0">
              <h2
                id="create-bot-modal-title"
                className="text-sm font-semibold text-foreground flex items-center gap-1.5"
              >
                <Bot className="h-4 w-4 text-muted" aria-hidden="true" />
                <span>Nuevo Bot</span>
              </h2>
              <p className="text-xs text-muted truncate">
                {name.trim() || "Configurá identidad, color y modelo del bot"}
                {slug.trim() ? ` · @${slug.trim().toLowerCase()}` : ""}
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Cerrar modal de nuevo bot"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3">
          {agentPresets.length > 0 && (
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-secondary">
                Plantilla predeterminada (SKILL.md)
              </label>
              <select
                aria-label="Plantilla predeterminada de agente (SKILL.md)"
                value={selectedPresetSlug}
                onChange={(e) => handleSelectPreset(e.target.value)}
                className={inputBase}
              >
                <option value="">Personalizado (desde cero)</option>
                {agentPresets.map((p) => (
                  <option key={p.slug} value={p.slug}>
                    @{p.slug} — {p.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-secondary">Slug (@mención)</label>
              <input
                aria-label="Slug del agente"
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                placeholder="slug (ej: investigador)"
                className={inputBase}
                required
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-secondary">Nombre visible</label>
              <input
                aria-label="Nombre visible del agente"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Nombre visible"
                className={inputBase}
                required
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] font-medium text-secondary">Color de avatar</p>
            <div className="flex flex-wrap items-center gap-2">
              {AVATAR_SWATCHES.map((swatch) => {
                const selected = avatarColor.toLowerCase() === swatch.hex.toLowerCase();
                return (
                  <button
                    key={swatch.hex}
                    type="button"
                    aria-label={`Color ${swatch.name}`}
                    aria-pressed={selected}
                    title={swatch.name}
                    onClick={() => setAvatarColor(swatch.hex)}
                    style={{ backgroundColor: swatch.hex }}
                    className={`h-6 w-6 rounded-full transition-transform cursor-pointer ${
                      selected
                        ? "scale-110 ring-2 ring-foreground ring-offset-2 ring-offset-elevated"
                        : "opacity-80 hover:opacity-100 hover:scale-105"
                    }`}
                  />
                );
              })}
            </div>
          </div>

          {providers.length > 0 && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div className="space-y-1">
                <label className="text-[11px] font-medium text-secondary">Proveedor</label>
                <select
                  aria-label="Proveedor para nuevo agente"
                  value={providerId}
                  onChange={(e) => handleSelectProvider(e.target.value)}
                  className={inputBase}
                >
                  <option value="">Proveedor: Mock local</option>
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.provider_type})
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1">
                <label className="text-[11px] font-medium text-secondary">Modelo</label>
                {models.length > 0 ? (
                  <select
                    aria-label="Modelo para nuevo agente"
                    value={modelId}
                    onChange={(e) => setModelId(e.target.value)}
                    className={inputBase}
                  >
                    {models.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.id}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    aria-label="Model ID para nuevo agente"
                    value={modelId}
                    onChange={(e) => setModelId(e.target.value)}
                    placeholder="model_id (ej: deepseek-v4.1-flash)"
                    className={inputBase}
                  />
                )}
              </div>
            </div>
          )}

          {(selectedPresetSlug || instructions) && (
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-secondary">
                Instrucciones iniciales{" "}
                {selectedPresetSlug && (
                  <span className="font-mono text-muted">
                    ({agentPresets.find((p) => p.slug === selectedPresetSlug)?.skill_filename})
                  </span>
                )}
              </label>
              <textarea
                aria-label="Instrucciones iniciales del agente"
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
                rows={4}
                className={inputBase}
              />
            </div>
          )}

          <label className="flex items-center gap-2 text-xs text-muted cursor-pointer pt-1">
            <input
              type="checkbox"
              checked={sendOpencodeSession}
              onChange={(e) => setSendOpencodeSession(e.target.checked)}
            />
            <span>Enviar header x-opencode-session</span>
          </label>

          <div className="flex items-center justify-end gap-2 pt-2 border-t border-border-subtle">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-border-strong bg-surface px-4 py-2 text-xs font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={submitting || !slug.trim() || !name.trim()}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
            >
              {submitting ? "Creando..." : "Crear"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
