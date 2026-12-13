"use client";

import { Plus, Slash, Trash2, X } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import {
  deleteCustomQuickCommand,
  QuickCommand,
  saveCustomQuickCommand,
} from "@/lib/quickCommands";

interface QuickCommandsModalProps {
  open: boolean;
  projectId: string | null;
  projectName?: string;
  commands: QuickCommand[];
  onCommandsChange: (next: QuickCommand[]) => void;
  onSelectCommand: (cmd: QuickCommand) => void;
  onClose: () => void;
}

const inputClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

const SCOPE_BADGE: Record<QuickCommand["scope"], string> = {
  builtin:
    "border-indigo-200 bg-indigo-50 text-indigo-700 dark:border-sky-500/35 dark:bg-sky-500/15 dark:text-sky-300",
  global:
    "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-500/15 dark:text-emerald-300",
  project:
    "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-500/35 dark:bg-amber-500/15 dark:text-amber-300",
};

const SCOPE_LABEL: Record<QuickCommand["scope"], string> = {
  builtin: "Preset",
  global: "Global",
  project: "Proyecto",
};

export function QuickCommandsModal({
  open,
  projectId,
  projectName,
  commands,
  onCommandsChange,
  onSelectCommand,
  onClose,
}: QuickCommandsModalProps) {
  const [cmdName, setCmdName] = useState("");
  const [cmdDesc, setCmdDesc] = useState("");
  const [cmdSlug, setCmdSlug] = useState("");
  const [cmdTemplate, setCmdTemplate] = useState("");
  const [cmdScope, setCmdScope] = useState<"global" | "project">("project");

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

  if (!open) return null;

  function handleCreate(e: FormEvent) {
    e.preventDefault();
    if (!cmdName.trim() || !cmdTemplate.trim()) return;
    const next = saveCustomQuickCommand(
      {
        command: cmdName,
        description: cmdDesc,
        template: cmdTemplate,
        preferredSlug: cmdSlug,
        scope: projectId ? cmdScope : "global",
      },
      projectId
    );
    onCommandsChange(next);
    setCmdName("");
    setCmdDesc("");
    setCmdSlug("");
    setCmdTemplate("");
  }

  function handleDelete(cmd: QuickCommand) {
    const next = deleteCustomQuickCommand(cmd, projectId);
    onCommandsChange(next);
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
        aria-labelledby="quick-commands-modal-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl max-h-[85vh] flex flex-col rounded-2xl border border-border-strong bg-elevated p-5 shadow-2xl gap-4 text-foreground"
      >
        <div className="flex items-start justify-between gap-3 shrink-0">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-accent/15 text-accent shrink-0">
              <Slash className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <h2 id="quick-commands-modal-title" className="text-sm font-semibold text-foreground">
                Comandos rápidos y prompts guardados (/)
              </h2>
              <p className="text-xs text-muted">
                Escribí <code className="font-mono">/</code> en el chat para autocompletar. Variables:{" "}
                <code className="font-mono">{"{{agent}}"}</code>,{" "}
                <code className="font-mono">{"{{project}}"}</code>,{" "}
                <code className="font-mono">{"{{room}}"}</code>,{" "}
                <code className="font-mono">{"{{date}}"}</code>.
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Cerrar comandos rápidos"
            onClick={onClose}
            className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto space-y-4 pr-1">
          <form
            onSubmit={handleCreate}
            className="rounded-xl border border-border-subtle bg-surface p-3.5 space-y-2.5"
          >
            <p className="text-xs font-semibold text-foreground">Nuevo comando rápido</p>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <input
                aria-label="Nombre del comando"
                value={cmdName}
                onChange={(e) => setCmdName(e.target.value)}
                placeholder="comando (ej: deploy-check)"
                className={inputClass}
              />
              <input
                aria-label="Agente sugerido opcional"
                value={cmdSlug}
                onChange={(e) => setCmdSlug(e.target.value)}
                placeholder="slug sugerido (ej: qa)"
                className={inputClass}
              />
              <select
                aria-label="Alcance del comando"
                value={projectId ? cmdScope : "global"}
                onChange={(e) => setCmdScope(e.target.value as "global" | "project")}
                disabled={!projectId}
                className={inputClass}
              >
                {projectId && (
                  <option value="project">
                    Solo proyecto ({projectName || "actual"})
                  </option>
                )}
                <option value="global">Global (todos los proyectos)</option>
              </select>
            </div>
            <input
              aria-label="Descripción corta del comando"
              value={cmdDesc}
              onChange={(e) => setCmdDesc(e.target.value)}
              placeholder="Descripción breve (qué hace este prompt)..."
              className={inputClass}
            />
            <textarea
              aria-label="Plantilla del prompt"
              value={cmdTemplate}
              onChange={(e) => setCmdTemplate(e.target.value)}
              rows={2}
              placeholder="{{agent}} Revisá {{project}} y verificá..."
              className={inputClass}
            />
            <button
              type="submit"
              disabled={!cmdName.trim() || !cmdTemplate.trim()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Guardar comando</span>
            </button>
          </form>

          <ul className="space-y-2">
            {commands.map((cmd) => (
              <li
                key={cmd.id}
                className="rounded-xl border border-border-subtle bg-surface p-3 flex items-start justify-between gap-3"
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-semibold text-accent">
                      /{cmd.command}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.25 text-[10px] font-medium ${
                        SCOPE_BADGE[cmd.scope]
                      }`}
                    >
                      {SCOPE_LABEL[cmd.scope]}
                    </span>
                    {cmd.preferredSlug && (
                      <span className="font-mono text-[11px] text-muted">
                        @{cmd.preferredSlug}
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-secondary">{cmd.description}</p>
                  <p className="font-mono text-[11px] text-muted truncate">{cmd.template}</p>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      onSelectCommand(cmd);
                      onClose();
                    }}
                    className="rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-xs font-medium text-foreground hover:text-accent hover:border-accent/50 transition-colors cursor-pointer"
                  >
                    Usar
                  </button>
                  {cmd.scope !== "builtin" && (
                    <button
                      type="button"
                      aria-label={`Eliminar comando /${cmd.command}`}
                      onClick={() => handleDelete(cmd)}
                      className="rounded-lg p-1.5 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
