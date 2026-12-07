"use client";

import { ArrowLeft, Plus } from "lucide-react";
import { WorkflowTemplateItem } from "@/lib/api";

interface WorkflowTemplatesGalleryProps {
  templates: WorkflowTemplateItem[];
  creatingKey: string | null;
  canCancel: boolean;
  onSelectTemplate: (template: WorkflowTemplateItem) => void;
  onCancel: () => void;
}

const PREVIEW_TONE_CLASSES: Record<string, { fill: string; stroke: string }> = {
  amber: { fill: "rgba(180, 106, 24, 0.28)", stroke: "#d97706" },
  emerald: { fill: "rgba(16, 185, 129, 0.24)", stroke: "#10b981" },
  blue: { fill: "rgba(59, 130, 246, 0.24)", stroke: "#3b82f6" },
  terracotta: { fill: "rgba(217, 95, 67, 0.26)", stroke: "#e06d53" },
  purple: { fill: "rgba(139, 92, 246, 0.24)", stroke: "#8b5cf6" },
  magenta: { fill: "rgba(192, 72, 138, 0.24)", stroke: "#d946ef" },
};

export function WorkflowTemplatesGallery({
  templates,
  creatingKey,
  canCancel,
  onSelectTemplate,
  onCancel,
}: WorkflowTemplatesGalleryProps) {
  return (
    <div
      className="relative flex-1 min-h-0 overflow-y-auto px-6 py-10 flex flex-col items-center justify-center"
      style={{
        backgroundImage:
          "radial-gradient(circle, color-mix(in srgb, var(--text-muted) 28%, transparent) 1px, transparent 1px)",
        backgroundSize: "20px 20px",
      }}
    >
      {canCancel && (
        <button
          type="button"
          onClick={onCancel}
          className="absolute top-4 left-4 inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface/90 px-3 py-1.5 text-xs font-medium text-secondary hover:text-foreground transition-colors cursor-pointer"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Volver al lienzo</span>
        </button>
      )}

      <div className="w-full max-w-5xl space-y-8">
        <div className="text-center space-y-1.5">
          <h2 className="text-2xl font-semibold tracking-tight text-foreground">
            Empieza con una plantilla
          </h2>
          <p className="text-xs text-muted">
            Elegí un flujo listo para personalizar o abrí un lienzo en blanco para armarlo desde cero.
          </p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
          {templates.map((tpl) => {
            const isBlank = tpl.key === "blank";
            const isCreating = creatingKey === tpl.key;
            return (
              <button
                key={tpl.key}
                type="button"
                disabled={creatingKey !== null}
                onClick={() => onSelectTemplate(tpl)}
                className="group flex flex-col rounded-2xl border border-border-subtle bg-surface/95 p-3.5 text-left transition-all hover:border-border-strong hover:bg-elevated/90 hover:-translate-y-0.5 hover:shadow-xl disabled:opacity-60 cursor-pointer"
              >
                <div
                  className="relative h-36 w-full rounded-xl border border-border-subtle bg-canvas/90 overflow-hidden flex items-center justify-center"
                  style={{
                    backgroundImage:
                      "radial-gradient(circle, color-mix(in srgb, var(--text-muted) 25%, transparent) 1px, transparent 1px)",
                    backgroundSize: "14px 14px",
                  }}
                >
                  {isBlank ? (
                    <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border-strong bg-elevated text-secondary group-hover:text-foreground group-hover:scale-105 transition-transform">
                      <Plus className="h-4 w-4" aria-hidden="true" />
                    </span>
                  ) : (
                    <svg
                      viewBox="0 0 260 116"
                      className="w-full h-full"
                      aria-hidden="true"
                    >
                      {tpl.preview.edges.map(([x1, y1, x2, y2], idx) => {
                        const midX = (x1 + x2) / 2;
                        return (
                          <path
                            key={idx}
                            d={`M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`}
                            fill="none"
                            stroke="color-mix(in srgb, var(--text-muted) 55%, transparent)"
                            strokeWidth="1.5"
                          />
                        );
                      })}
                      {tpl.preview.nodes.map((node, idx) => {
                        const palette = PREVIEW_TONE_CLASSES[node.tone] ?? PREVIEW_TONE_CLASSES.blue;
                        return (
                          <rect
                            key={idx}
                            x={node.x}
                            y={node.y}
                            width={node.w}
                            height={node.h}
                            rx={6}
                            fill={palette.fill}
                            stroke={palette.stroke}
                            strokeWidth="1.25"
                          />
                        );
                      })}
                    </svg>
                  )}
                </div>

                <div className="pt-3 px-0.5 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[13px] font-semibold text-foreground">
                      {tpl.name}
                    </h3>
                    {isCreating && (
                      <span className="text-[10px] font-medium text-accent">Creando...</span>
                    )}
                  </div>
                  {!isBlank && (
                    <p className="text-xs text-muted leading-relaxed line-clamp-2">
                      {tpl.description}
                    </p>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
