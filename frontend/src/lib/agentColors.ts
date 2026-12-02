export interface AgentColorStyle {
  text: string;
  borderLeft: string;
  dot: string;
  chip: string;
}

const AGENT_PALETTE: readonly AgentColorStyle[] = [
  {
    text: "text-indigo-700 dark:text-sky-300",
    borderLeft: "border-l-indigo-500 dark:border-l-sky-400",
    dot: "bg-indigo-500 dark:bg-sky-400",
    chip: "border-indigo-200 bg-indigo-50 text-indigo-700 dark:border-sky-500/35 dark:bg-sky-500/15 dark:text-sky-300",
  },
  {
    text: "text-emerald-700 dark:text-emerald-300",
    borderLeft: "border-l-emerald-500 dark:border-l-emerald-400",
    dot: "bg-emerald-500 dark:bg-emerald-400",
    chip: "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/35 dark:bg-emerald-500/15 dark:text-emerald-300",
  },
  {
    text: "text-violet-700 dark:text-purple-300",
    borderLeft: "border-l-violet-500 dark:border-l-purple-400",
    dot: "bg-violet-500 dark:bg-purple-400",
    chip: "border-violet-200 bg-violet-50 text-violet-700 dark:border-purple-500/35 dark:bg-purple-500/15 dark:text-purple-300",
  },
  {
    text: "text-amber-800 dark:text-amber-300",
    borderLeft: "border-l-amber-500 dark:border-l-amber-400",
    dot: "bg-amber-500 dark:bg-amber-400",
    chip: "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-500/35 dark:bg-amber-500/15 dark:text-amber-300",
  },
  {
    text: "text-rose-700 dark:text-rose-300",
    borderLeft: "border-l-rose-500 dark:border-l-rose-400",
    dot: "bg-rose-500 dark:bg-rose-400",
    chip: "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/35 dark:bg-rose-500/15 dark:text-rose-300",
  },
  {
    text: "text-cyan-800 dark:text-cyan-300",
    borderLeft: "border-l-cyan-600 dark:border-l-cyan-400",
    dot: "bg-cyan-600 dark:bg-cyan-400",
    chip: "border-cyan-200 bg-cyan-50 text-cyan-800 dark:border-cyan-500/35 dark:bg-cyan-500/15 dark:text-cyan-300",
  },
  {
    text: "text-fuchsia-700 dark:text-fuchsia-300",
    borderLeft: "border-l-fuchsia-500 dark:border-l-fuchsia-400",
    dot: "bg-fuchsia-500 dark:bg-fuchsia-400",
    chip: "border-fuchsia-200 bg-fuchsia-50 text-fuchsia-700 dark:border-fuchsia-500/35 dark:bg-fuchsia-500/15 dark:text-fuchsia-300",
  },
  {
    text: "text-teal-800 dark:text-teal-300",
    borderLeft: "border-l-teal-600 dark:border-l-teal-400",
    dot: "bg-teal-600 dark:bg-teal-400",
    chip: "border-teal-200 bg-teal-50 text-teal-800 dark:border-teal-500/35 dark:bg-teal-500/15 dark:text-teal-300",
  },
];

export function getAgentColor(key: string): AgentColorStyle {
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return AGENT_PALETTE[hash % AGENT_PALETTE.length];
}

export interface AvatarSwatch {
  name: string;
  hex: string;
}

export const AVATAR_SWATCHES: readonly AvatarSwatch[] = [
  { name: "Violeta", hex: "#8b5cf6" },
  { name: "Esmeralda", hex: "#22c55e" },
  { name: "Naranja", hex: "#f97316" },
  { name: "Azul", hex: "#3b82f6" },
  { name: "Rosa", hex: "#ec4899" },
  { name: "Cian", hex: "#06b6d4" },
  { name: "Ámbar", hex: "#f59e0b" },
  { name: "Índigo", hex: "#6366f1" },
];

export type BotAvatarShape = "circle" | "rounded" | "hexagon" | "shield" | "diamond";

export interface AvatarShapeOption {
  id: BotAvatarShape;
  label: string;
}

export const AVATAR_SHAPES: readonly AvatarShapeOption[] = [
  { id: "circle", label: "Círculo" },
  { id: "rounded", label: "Cuadrado" },
  { id: "hexagon", label: "Hexágono" },
  { id: "shield", label: "Escudo" },
  { id: "diamond", label: "Rombo" },
];

export function resolveAgentAvatarShape(shape?: string | null): BotAvatarShape {
  switch (shape) {
    case "rounded":
    case "hexagon":
    case "shield":
    case "diamond":
      return shape;
    default:
      return "circle";
  }
}

export function resolveAgentAvatarColor(
  avatarColor?: string | null,
  fallbackKey = "bot"
): string {
  const trimmed = (avatarColor || "").trim();
  if (/^#[0-9a-fA-F]{6}$/.test(trimmed) && trimmed.toLowerCase() !== "#38bdf8") {
    return trimmed;
  }
  let hash = 0;
  for (let i = 0; i < fallbackKey.length; i += 1) {
    hash = (hash * 31 + fallbackKey.charCodeAt(i)) >>> 0;
  }
  return AVATAR_SWATCHES[hash % AVATAR_SWATCHES.length].hex;
}
