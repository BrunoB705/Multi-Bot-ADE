"use client";

import { Pencil, X } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import { AvatarColorPicker, AvatarShapePicker, BotAvatar } from "@/components/BotAvatar";
import {
  BotAvatarShape,
  resolveAgentAvatarColor,
  resolveAgentAvatarShape,
} from "@/lib/agentColors";
import { AgentProfile, apiFetch } from "@/lib/api";

interface EditBotAppearanceModalProps {
  agent: AgentProfile | null;
  projectId: string | null;
  onClose: () => void;
  onSaved: () => Promise<void> | void;
  onError: (msg: string | null) => void;
}

export function EditBotAppearanceModal({
  agent,
  projectId,
  onClose,
  onSaved,
  onError,
}: EditBotAppearanceModalProps) {
  const [name, setName] = useState("");
  const [color, setColor] = useState("#38bdf8");
  const [shape, setShape] = useState<BotAvatarShape>("circle");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!agent) return;
    setName(agent.name || "");
    setColor(resolveAgentAvatarColor(agent.avatar_color, agent.slug || "bot"));
    setShape(resolveAgentAvatarShape(agent.avatar_shape));
  }, [agent]);

  useEffect(() => {
    if (!agent) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [agent, onClose]);

  if (!agent || !projectId) return null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!agent || !projectId || !name.trim()) return;
    onError(null);
    setSubmitting(true);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/agents/${agent.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: name.trim(),
          avatar_color: color,
          avatar_shape: shape,
        }),
      });
      await onSaved();
      onClose();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar el bot");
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
        aria-labelledby="edit-bot-modal-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-2xl border border-border-strong bg-elevated p-5 shadow-2xl space-y-4 text-foreground"
      >
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <BotAvatar
              slug={agent.slug}
              name={name || agent.name}
              color={color}
              shape={shape}
              size="lg"
            />
            <div className="min-w-0">
              <h2
                id="edit-bot-modal-title"
                className="text-sm font-semibold text-foreground flex items-center gap-1.5"
              >
                <Pencil className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                <span>Editar Bot</span>
              </h2>
              <p className="text-xs text-muted font-mono truncate">@{agent.slug}</p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Cerrar modal de edición de bot"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3.5">
          <div className="space-y-1">
            <label htmlFor="sidebar-edit-bot-name" className="text-[11px] font-medium text-secondary">
              Nombre visible
            </label>
            <input
              id="sidebar-edit-bot-name"
              aria-label="Nombre visible del bot"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Nombre visible"
              className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent"
              required
            />
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] font-medium text-secondary">Color del avatar</p>
            <AvatarColorPicker value={color} onChange={setColor} swatchSize="md" />
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] font-medium text-secondary">Forma del avatar</p>
            <AvatarShapePicker value={shape} color={color} onChange={setShape} />
          </div>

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
              disabled={submitting || !name.trim()}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
            >
              {submitting ? "Guardando..." : "Guardar"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
