"use client";

import { resolveAgentAvatarColor } from "@/lib/agentColors";

export type BotAvatarSize = "xs" | "sm" | "md" | "lg";

interface BotAvatarProps {
  slug?: string;
  name?: string;
  color?: string | null;
  size?: BotAvatarSize;
  status?: string;
  showStatus?: boolean;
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
  size = "md",
  status,
  showStatus = false,
  className = "",
}: BotAvatarProps) {
  const hex = resolveAgentAvatarColor(color, slug || name || "bot");
  const isWorking = status === "thinking" || status === "working";
  const statusDot = showStatus ? getStatusDotClass(status) : null;

  return (
    <span
      className={`relative inline-flex shrink-0 items-center justify-center rounded-full ring-1 ring-inset ring-black/10 dark:ring-white/15 select-none ${SIZE_CLASSES[size]} ${className}`}
      style={{ backgroundColor: hex }}
      title={name ? `${name} (@${slug})` : `@${slug}`}
      aria-hidden="true"
    >
      <svg
        viewBox="0 0 24 24"
        className={`h-[72%] w-[72%] ${isWorking ? "bot-avatar-working" : ""}`}
        fill="none"
      >
        <rect x="7" y="7.5" width="3.2" height="8" rx="1.6" fill="rgba(255,255,255,0.96)" />
        <rect x="13.8" y="7.5" width="3.2" height="8" rx="1.6" fill="rgba(255,255,255,0.96)" />
      </svg>
      {statusDot && (
        <span
          className={`absolute -bottom-0.5 -right-0.5 rounded-full ring-2 ring-surface ${DOT_SIZE_CLASSES[size]} ${statusDot}`}
        />
      )}
    </span>
  );
}
