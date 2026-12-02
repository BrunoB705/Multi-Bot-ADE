"use client";

import {
  AVATAR_SHAPES,
  AVATAR_SWATCHES,
  BotAvatarShape,
  resolveAgentAvatarColor,
  resolveAgentAvatarShape,
} from "@/lib/agentColors";

export type BotAvatarSize = "xs" | "sm" | "md" | "lg";

interface BotAvatarProps {
  slug?: string;
  name?: string;
  color?: string | null;
  shape?: BotAvatarShape | string | null;
  size?: BotAvatarSize;
  status?: string;
  showStatus?: boolean;
  ringed?: boolean;
  className?: string;
}

const SIZE_CLASSES: Record<BotAvatarSize, string> = {
  xs: "h-5 w-5",
  sm: "h-6 w-6",
  md: "h-8 w-8",
  lg: "h-10 w-10",
};

const DOT_SIZE_CLASSES: Record<BotAvatarSize, string> = {
  xs: "h-1.5 w-1.5",
  sm: "h-2 w-2",
  md: "h-2.5 w-2.5",
  lg: "h-3 w-3",
};

const POLYGON_PATHS: Record<Exclude<BotAvatarShape, "circle" | "rounded">, string> = {
  hexagon: "M12 1.3L21.3 6.65V17.35L12 22.7L2.7 17.35V6.65L12 1.3Z",
  shield: "M12 1.6L20.8 4.8V11.8C20.8 16.9 17.1 20.8 12 22.6C6.9 20.8 3.2 16.9 3.2 11.8V4.8L12 1.6Z",
  diamond: "M12 1.3L22.7 12L12 22.7L1.3 12L12 1.3Z",
};

function getStatusDotClass(status?: string): string | null {
  switch (status) {
    case "thinking":
    case "working":
      return "bg-emerald-400 animate-pulse";
    case "awaiting_approval":
    case "waiting_for_input":
      return "bg-amber-400";
    case "in_call":
      return "bg-purple-400";
    case "failed":
      return "bg-red-500";
    case "disabled":
      return "bg-zinc-500";
    default:
      return null;
  }
}

export function BotAvatar({
  slug = "bot",
  name,
  color,
  shape,
  size = "md",
  status,
  showStatus = false,
  ringed = false,
  className = "",
}: BotAvatarProps) {
  const hex = resolveAgentAvatarColor(color, slug || name || "bot");
  const resolvedShape = resolveAgentAvatarShape(shape);
  const isWorking = status === "thinking" || status === "working";
  const statusDot = showStatus ? getStatusDotClass(status) : null;
  const eyesScaleClass =
    resolvedShape === "diamond"
      ? "h-[56%] w-[56%]"
      : resolvedShape === "shield" || resolvedShape === "hexagon"
        ? "h-[66%] w-[66%]"
        : "h-[72%] w-[72%]";

  return (
    <span
      data-avatar-shape={resolvedShape}
      className={`relative inline-flex shrink-0 items-center justify-center select-none ${SIZE_CLASSES[size]} ${className}`}
      title={name ? `${name} (@${slug})` : `@${slug}`}
      aria-hidden="true"
    >
      {resolvedShape === "circle" || resolvedShape === "rounded" ? (
        <span
          className={`absolute inset-0 ${
            resolvedShape === "circle" ? "rounded-full" : "rounded-[28%]"
          } ${
            ringed
              ? "ring-2 ring-canvas"
              : "ring-1 ring-inset ring-black/10 dark:ring-white/15"
          }`}
          style={{ backgroundColor: hex }}
        />
      ) : (
        <svg viewBox="0 0 24 24" className="absolute inset-0 h-full w-full" fill="none">
          <path
            d={POLYGON_PATHS[resolvedShape]}
            fill={hex}
            stroke={ringed ? "var(--color-canvas, #0f172a)" : "rgba(255,255,255,0.22)"}
            strokeWidth={ringed ? 1.8 : 0.9}
            strokeLinejoin="round"
          />
        </svg>
      )}
      <svg
        viewBox="0 0 24 24"
        className={`relative z-10 ${eyesScaleClass} ${isWorking ? "bot-avatar-working" : ""}`}
        fill="none"
      >
        <rect x="7" y="7.5" width="3.2" height="8" rx="1.6" fill="rgba(255,255,255,0.96)" />
        <rect x="13.8" y="7.5" width="3.2" height="8" rx="1.6" fill="rgba(255,255,255,0.96)" />
      </svg>
      {statusDot && (
        <span
          className={`absolute -bottom-0.5 -right-0.5 z-20 rounded-full ring-2 ring-surface ${DOT_SIZE_CLASSES[size]} ${statusDot}`}
        />
      )}
    </span>
  );
}

interface AvatarShapePickerProps {
  value: BotAvatarShape;
  color: string;
  onChange: (next: BotAvatarShape) => void;
  size?: "sm" | "md";
}

export function AvatarShapePicker({
  value,
  color,
  onChange,
  size = "sm",
}: AvatarShapePickerProps) {
  const activeShape = resolveAgentAvatarShape(value);
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Forma del avatar">
      {AVATAR_SHAPES.map((opt) => {
        const selected = activeShape === opt.id;
        return (
          <button
            key={opt.id}
            type="button"
            aria-label={`Forma ${opt.label}`}
            aria-pressed={selected}
            title={opt.label}
            onClick={() => onChange(opt.id)}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-2 py-1 text-[11px] transition-colors cursor-pointer ${
              selected
                ? "border-accent bg-accent/15 text-foreground font-semibold"
                : "border-border-subtle bg-surface text-muted hover:text-foreground hover:border-border-strong"
            }`}
          >
            <BotAvatar color={color} shape={opt.id} size={size === "md" ? "sm" : "xs"} />
            <span>{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}

interface AvatarColorPickerProps {
  value: string;
  onChange: (nextHex: string) => void;
  swatchSize?: "sm" | "md";
}

export function AvatarColorPicker({
  value,
  onChange,
  swatchSize = "sm",
}: AvatarColorPickerProps) {
  const sizeCls = swatchSize === "md" ? "h-6 w-6" : "h-5 w-5";
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Color del avatar">
      {AVATAR_SWATCHES.map((swatch) => {
        const selected = value.toLowerCase() === swatch.hex.toLowerCase();
        return (
          <button
            key={swatch.hex}
            type="button"
            aria-label={`Color ${swatch.name}`}
            aria-pressed={selected}
            title={swatch.name}
            onClick={() => onChange(swatch.hex)}
            style={{ backgroundColor: swatch.hex }}
            className={`${sizeCls} rounded-full transition-transform cursor-pointer ${
              selected
                ? "scale-110 ring-2 ring-foreground ring-offset-2 ring-offset-surface"
                : "opacity-80 hover:opacity-100 hover:scale-105"
            }`}
          />
        );
      })}
    </div>
  );
}
