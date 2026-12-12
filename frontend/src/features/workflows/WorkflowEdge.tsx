"use client";

import {
  BaseEdge,
  EdgeLabelRenderer,
  EdgeProps,
  getBezierPath,
  useReactFlow,
} from "@xyflow/react";
import { X } from "lucide-react";

export function WorkflowEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  sourceHandleId,
  selected,
  animated,
  style,
}: EdgeProps) {
  const { setEdges } = useReactFlow();
  const isErrorEdge = sourceHandleId === "error";
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          strokeWidth: selected ? 2.4 : 1.75,
          stroke: selected
            ? "var(--accent)"
            : animated
              ? "#38bdf8"
              : isErrorEdge
                ? "rgba(244, 63, 94, 0.72)"
                : "color-mix(in srgb, var(--text-muted) 65%, transparent)",
          strokeDasharray: "5 4",
          ...style,
        }}
      />
      <EdgeLabelRenderer>
        <div
          style={{
            position: "absolute",
            transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
            pointerEvents: "all",
          }}
          className="nodrag nopan group"
        >
          <button
            type="button"
            aria-label="Desconectar nodos"
            title="Desconectar"
            onClick={(e) => {
              e.stopPropagation();
              setEdges((eds) => eds.filter((edge) => edge.id !== id));
            }}
            className={`inline-flex h-5 w-5 items-center justify-center rounded-full border border-border-strong bg-surface text-muted hover:text-danger hover:border-danger/60 shadow transition-opacity cursor-pointer ${
              selected ? "opacity-100" : "opacity-0 hover:opacity-100 focus:opacity-100"
            }`}
          >
            <X className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
      </EdgeLabelRenderer>
    </>
  );
}
