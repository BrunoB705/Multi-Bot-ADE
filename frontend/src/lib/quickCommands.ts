export type QuickCommandScope = "builtin" | "global" | "project";

export interface QuickCommand {
  id: string;
  command: string; // sin "/" inicial, en minúsculas (ej: "review")
  description: string;
  template: string;
  preferredSlug?: string;
  scope: QuickCommandScope;
}

export const BUILTIN_QUICK_COMMANDS: readonly QuickCommand[] = [
  {
    id: "builtin-review",
    command: "review",
    description: "Pedir revisión de código, riesgos y mejoras",
    preferredSlug: "reviewer",
    template:
      "{{agent}} Revisá los últimos cambios en {{project}} con foco en bugs, seguridad y mantenibilidad. Diferenciá bloqueantes de sugerencias opcionales: ",
    scope: "builtin",
  },
  {
    id: "builtin-test",
    command: "test",
    description: "Diseñar o ejecutar casos de prueba y bordes",
    preferredSlug: "qa",
    template:
      "{{agent}} Diseñá y validá casos de prueba (casos felices y bordes) para {{room}} en {{project}}: ",
    scope: "builtin",
  },
  {
    id: "builtin-fix",
    command: "fix",
    description: "Diagnosticar y corregir un error concreto",
    preferredSlug: "coder",
    template:
      "{{agent}} Diagnosticá la causa raíz y proponé un fix mínimo y verificable para el siguiente problema: ",
    scope: "builtin",
  },
  {
    id: "builtin-plan",
    command: "plan",
    description: "Armar un plan paso a paso antes de implementar",
    preferredSlug: "coordinator",
    template:
      "{{agent}} Armá un plan conciso paso a paso (archivos, riesgos y verificación) antes de tocar código para: ",
    scope: "builtin",
  },
  {
    id: "builtin-resumen",
    command: "resumen",
    description: "Resumir estado actual, decisiones y próximos pasos",
    template:
      "{{agent}} Generá un resumen breve del estado actual de {{room}} ({{date}}): qué se resolvió, decisiones tomadas y próximos pasos.",
    scope: "builtin",
  },
  {
    id: "builtin-refactor",
    command: "refactor",
    description: "Proponer refactor limpio manteniendo comportamiento",
    preferredSlug: "coder",
    template:
      "{{agent}} Proponé un refactor para simplificar y reducir duplicación sin cambiar el comportamiento actual en: ",
    scope: "builtin",
  },
];

const GLOBAL_STORAGE_KEY = "mb_ade_quick_commands_global_v1";
const projectStorageKey = (projectId: string) =>
  `mb_ade_quick_commands_project_${projectId}_v1`;

function readStoredCommands(key: string, scope: "global" | "project"): QuickCommand[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (item): item is Omit<QuickCommand, "scope"> =>
          item &&
          typeof item.id === "string" &&
          typeof item.command === "string" &&
          typeof item.template === "string"
      )
      .map((item) => ({
        ...item,
        command: normalizeCommandName(item.command),
        description: typeof item.description === "string" ? item.description : "",
        scope,
      }));
  } catch {
    return [];
  }
}

function writeStoredCommands(key: string, items: QuickCommand[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(key, JSON.stringify(items));
  } catch {
    // ignore storage quota errors
  }
}

export function normalizeCommandName(raw: string): string {
  return raw
    .trim()
    .replace(/^\/+/, "")
    .toLowerCase()
    .replace(/[^a-z0-9_-]/g, "");
}

export function loadQuickCommands(projectId: string | null): QuickCommand[] {
  const globalCustom = readStoredCommands(GLOBAL_STORAGE_KEY, "global");
  const projectCustom = projectId
    ? readStoredCommands(projectStorageKey(projectId), "project")
    : [];

  // Project overrides global overrides builtin if same command name
  const byName = new Map<string, QuickCommand>();
  for (const cmd of BUILTIN_QUICK_COMMANDS) {
    byName.set(cmd.command, cmd);
  }
  for (const cmd of globalCustom) {
    if (cmd.command) byName.set(cmd.command, cmd);
  }
  for (const cmd of projectCustom) {
    if (cmd.command) byName.set(cmd.command, cmd);
  }
  return Array.from(byName.values());
}

export function saveCustomQuickCommand(
  input: {
    command: string;
    description: string;
    template: string;
    preferredSlug?: string;
    scope: "global" | "project";
  },
  projectId: string | null
): QuickCommand[] {
  const cleanName = normalizeCommandName(input.command);
  if (!cleanName || !input.template.trim()) {
    return loadQuickCommands(projectId);
  }
  const key =
    input.scope === "project" && projectId
      ? projectStorageKey(projectId)
      : GLOBAL_STORAGE_KEY;
  const effectiveScope: "global" | "project" =
    input.scope === "project" && projectId ? "project" : "global";

  const current = readStoredCommands(key, effectiveScope).filter(
    (c) => c.command !== cleanName
  );
  const created: QuickCommand = {
    id: `${effectiveScope}-${cleanName}-${Date.now()}`,
    command: cleanName,
    description: input.description.trim() || `Prompt guardado /${cleanName}`,
    template: input.template.trim(),
    preferredSlug: input.preferredSlug?.trim().replace(/^@/, "").toLowerCase() || undefined,
    scope: effectiveScope,
  };
  writeStoredCommands(key, [...current, created]);
  return loadQuickCommands(projectId);
}

export function deleteCustomQuickCommand(
  cmd: QuickCommand,
  projectId: string | null
): QuickCommand[] {
  if (cmd.scope === "builtin") return loadQuickCommands(projectId);
  const key =
    cmd.scope === "project" && projectId
      ? projectStorageKey(projectId)
      : GLOBAL_STORAGE_KEY;
  const remaining = readStoredCommands(key, cmd.scope).filter((c) => c.id !== cmd.id);
  writeStoredCommands(key, remaining);
  return loadQuickCommands(projectId);
}

export interface ExpandCommandContext {
  projectName?: string;
  roomTitle?: string;
  isGroupRoom: boolean;
  participantSlugs: string[];
}

export function expandQuickCommand(
  cmd: QuickCommand,
  ctx: ExpandCommandContext
): string {
  const lowerParticipants = ctx.participantSlugs.map((s) => s.toLowerCase());
  let resolvedAgent = "";

  if (cmd.preferredSlug) {
    const exact = ctx.participantSlugs.find(
      (s) => s.toLowerCase() === cmd.preferredSlug?.toLowerCase()
    );
    if (exact) {
      resolvedAgent = `@${exact}`;
    } else if (ctx.isGroupRoom && lowerParticipants.length > 0) {
      resolvedAgent = `@${ctx.participantSlugs[0]}`;
    }
  } else if (ctx.isGroupRoom && ctx.participantSlugs.length > 0) {
    resolvedAgent = `@${ctx.participantSlugs[0]}`;
  }

  const today = new Date().toISOString().slice(0, 10);

  return cmd.template
    .replaceAll("{{agent}}", resolvedAgent)
    .replaceAll("{{project}}", ctx.projectName || "el proyecto")
    .replaceAll("{{room}}", ctx.roomTitle || "esta sala")
    .replaceAll("{{date}}", today)
    .replace(/^\s+/, "");
}
