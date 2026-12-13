"use client";

import {
  Check,
  Lock,
  PanelLeftClose,
  Pencil,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Users,
  X,
} from "lucide-react";
import Link from "next/link";
import { FormEvent, PointerEvent as ReactPointerEvent, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { AgentProfile, APP_DISPLAY_NAME, Conversation, Project } from "@/lib/api";

export const SIDEBAR_MIN_WIDTH = 220;
export const SIDEBAR_MAX_WIDTH = 420;
export const SIDEBAR_DEFAULT_WIDTH = 264;

interface WorkspaceSidebarProps {
  collapsed: boolean;
  width: number;
  onWidthChange: (nextWidth: number) => void;
  mobileOpen: boolean;
  mainView: "chat" | "coder" | "workflows" | "settings";
  projects: Project[];
  activeProject: Project | null;
  agents: AgentProfile[];
  conversations: Conversation[];
  activeConv: Conversation | null;
  error: string | null;
  onDismissError: () => void;
  onCollapseDesktop: () => void;
  onCloseMobile: () => void;
  onOpenSearch: () => void;
  onSelectProject: (project: Project) => void;
  onCreateProject: (name: string) => Promise<void>;
  onRenameProject: (project: Project) => Promise<void>;
  onDeleteProject: (project: Project) => Promise<void>;
  onOpenCreateBotModal: () => void;
  onSelectBot: (agent: AgentProfile) => Promise<void>;
  onRenameAgent: (agent: AgentProfile) => Promise<void>;
  onDeleteAgent: (agent: AgentProfile) => Promise<void>;
  onOpenCreateConversationModal: () => void;
  onSelectConversation: (conv: Conversation) => void;
  onRenameConversation: (conv: Conversation) => Promise<void>;
  onDeleteConversation: (conv: Conversation) => Promise<void>;
}

const ACTIVE_STATUS_LABEL: Record<string, string> = {
  thinking: "pensando...",
  working: "trabajando...",
  awaiting_approval: "esperando aprobación",
  waiting_for_input: "esperando tu respuesta",
  in_call: "en llamada",
  failed: "error reciente",
};

export function WorkspaceSidebar({
  collapsed,
  width,
  onWidthChange,
  mobileOpen,
  mainView,
  projects,
  activeProject,
  agents,
  conversations,
  activeConv,
  error,
  onDismissError,
  onCollapseDesktop,
  onCloseMobile,
  onOpenSearch,
  onSelectProject,
  onCreateProject,
  onRenameProject,
  onDeleteProject,
  onOpenCreateBotModal,
  onSelectBot,
  onRenameAgent,
  onDeleteAgent,
  onOpenCreateConversationModal,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
}: WorkspaceSidebarProps) {
  const [showNewProjectInput, setShowNewProjectInput] = useState(false);
  const [newProjectName, setNewProjectName] = useState("");
  const [creatingProject, setCreatingProject] = useState(false);
  const [isResizing, setIsResizing] = useState(false);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));

  function handleResizeStart(e: ReactPointerEvent<HTMLDivElement>) {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = width;
    setIsResizing(true);
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const maxAllowed = Math.min(
      SIDEBAR_MAX_WIDTH,
      Math.max(SIDEBAR_MIN_WIDTH, window.innerWidth - 520)
    );

    const onPointerMove = (ev: PointerEvent) => {
      const next = Math.round(
        Math.min(maxAllowed, Math.max(SIDEBAR_MIN_WIDTH, startWidth + (ev.clientX - startX)))
      );
      onWidthChange(next);
    };

    const onPointerUp = () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      setIsResizing(false);
      document.body.style.userSelect = "";
      document.body.style.cursor = "";
    };

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
  }

  async function handleProjectSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = newProjectName.trim();
    if (!trimmed) return;
    setCreatingProject(true);
    try {
      await onCreateProject(trimmed);
      setNewProjectName("");
      setShowNewProjectInput(false);
    } finally {
      setCreatingProject(false);
    }
  }

  const sidebarContent = (isMobile: boolean) => (
    <div className="flex h-full flex-col bg-surface text-foreground">
      {/* Cabecera */}
      <div className="h-12 shrink-0 px-3.5 flex items-center justify-between gap-2 border-b border-border-subtle">
        <div className="flex items-center gap-2 min-w-0">
          <span className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-elevated border border-border-subtle text-foreground shrink-0">
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
          <span className="font-semibold text-[13px] tracking-tight text-foreground truncate">
            {APP_DISPLAY_NAME}
          </span>
        </div>
        <button
          type="button"
          aria-label={isMobile ? "Cerrar barra lateral" : "Colapsar barra lateral"}
          title={isMobile ? "Cerrar menú" : "Colapsar barra lateral"}
          onClick={isMobile ? onCloseMobile : onCollapseDesktop}
          className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
        >
          {isMobile ? (
            <X className="h-4 w-4" aria-hidden="true" />
          ) : (
            <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
      </div>

      {/* Buscador */}
      <div className="px-3 pt-3 pb-1 shrink-0">
        <button
          type="button"
          onClick={() => {
            if (isMobile) onCloseMobile();
            onOpenSearch();
          }}
          title="Búsqueda global (Ctrl+K)"
          className="w-full flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated/70 px-3 py-2 text-xs text-muted hover:text-foreground hover:border-border-strong transition-colors cursor-pointer"
        >
          <span className="inline-flex items-center gap-2">
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Buscar</span>
          </span>
          <kbd className="rounded border border-border-strong bg-surface px-1.5 py-0.5 font-mono text-[10px] text-muted">
            Ctrl+K
          </kbd>
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="mx-3 mt-2 rounded-xl border border-danger/30 bg-red-50 dark:bg-red-500/10 px-2.5 py-2 text-[11px] font-medium text-red-700 dark:text-red-300 flex items-start justify-between gap-2"
        >
          <span className="leading-snug">{error}</span>
          <button
            type="button"
            aria-label="Descartar error"
            onClick={onDismissError}
            className="shrink-0 opacity-70 hover:opacity-100 cursor-pointer"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Cuerpo scrollable */}
      <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin px-3 py-3 space-y-5">
        {/* Proyectos (compacto) */}
        <section className="space-y-2">
          <div className="flex items-center justify-between gap-1 px-1">
            <h2 className="text-[11px] font-medium text-muted">Proyecto</h2>
            <div className="flex items-center gap-0.5">
              {activeProject && (
                <>
                  <button
                    type="button"
                    aria-label={`Renombrar proyecto ${activeProject.name}`}
                    title="Renombrar proyecto"
                    onClick={() => void onRenameProject(activeProject)}
                    className="rounded-md p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
                  >
                    <Pencil className="h-3 w-3" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label={`Eliminar proyecto ${activeProject.name}`}
                    title="Eliminar proyecto"
                    onClick={() => void onDeleteProject(activeProject)}
                    className="rounded-md p-1 text-muted hover:text-danger hover:bg-red-50 dark:hover:bg-red-500/10 transition-colors cursor-pointer"
                  >
                    <Trash2 className="h-3 w-3" aria-hidden="true" />
                  </button>
                </>
              )}
              <button
                type="button"
                aria-label="Nuevo proyecto"
                title="Nuevo proyecto"
                onClick={() => setShowNewProjectInput((v) => !v)}
                className="rounded-md p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          </div>

          {projects.length > 0 ? (
            <select
              aria-label="Proyecto activo"
              value={activeProject?.id || ""}
              onChange={(e) => {
                const found = projects.find((p) => p.id === e.target.value);
                if (found) onSelectProject(found);
              }}
              className="w-full rounded-xl border border-border-subtle bg-elevated/80 px-2.5 py-2 text-xs font-medium text-foreground focus:border-border-strong focus:outline-none"
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          ) : (
            <p className="px-1 text-xs text-muted">Creá tu primer proyecto para empezar.</p>
          )}

          {showNewProjectInput && (
            <form onSubmit={handleProjectSubmit} className="flex items-center gap-1.5">
              <input
                aria-label="Nombre del nuevo proyecto"
                autoFocus
                value={newProjectName}
                onChange={(e) => setNewProjectName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    setShowNewProjectInput(false);
                    setNewProjectName("");
                  }
                }}
                placeholder="Nuevo proyecto..."
                className="flex-1 min-w-0 rounded-xl border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground placeholder:text-muted focus:border-accent"
              />
              <button
                type="submit"
                aria-label="Crear proyecto"
                disabled={creatingProject || !newProjectName.trim()}
                className="inline-flex h-7 w-7 items-center justify-center rounded-xl bg-accent text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer shrink-0"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </form>
          )}
        </section>

        {/* Bots */}
        {activeProject && (
          <section className="space-y-1.5">
            <div className="flex items-center justify-between gap-2 px-1">
              <div className="flex items-center gap-1.5">
                <h2 className="text-[11px] font-medium text-muted">Bots</h2>
                <span className="text-[11px] font-mono text-muted">{agents.length}</span>
              </div>
              <button
                type="button"
                aria-label="Nuevo bot"
                title="Crear nuevo bot"
                onClick={() => {
                  if (isMobile) onCloseMobile();
                  onOpenCreateBotModal();
                }}
                className="rounded-md p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            {agents.length === 0 ? (
              <button
                type="button"
                onClick={() => {
                  if (isMobile) onCloseMobile();
                  onOpenCreateBotModal();
                }}
                className="w-full rounded-xl border border-dashed border-border-strong px-3 py-2.5 text-left text-xs text-muted hover:text-foreground hover:bg-elevated/60 transition-colors cursor-pointer"
              >
                + Creá tu primer bot
              </button>
            ) : (
              <ul className="space-y-0.5">
                {agents.map((a) => {
                  const isActiveDirect =
                    mainView === "chat" &&
                    activeConv?.type === "direct" &&
                    activeConv.participant_agent_ids.includes(a.id);
                  const activeStatusText = ACTIVE_STATUS_LABEL[a.observable_status];
                  const subtitle = activeStatusText
                    ? activeStatusText
                    : `@${a.slug} · ${a.model_id}`;

                  return (
                    <li
                      key={a.id}
                      className={`group relative flex items-center gap-1 rounded-xl transition-colors ${
                        isActiveDirect
                          ? "bg-elevated text-foreground"
                          : "text-secondary hover:bg-elevated/60 hover:text-foreground"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          if (isMobile) onCloseMobile();
                          void onSelectBot(a);
                        }}
                        className="flex-1 min-w-0 flex items-center gap-2.5 px-2.5 py-2 text-left cursor-pointer"
                      >
                        <BotAvatar
                          slug={a.slug}
                          name={a.name}
                          color={a.avatar_color}
                          shape={a.avatar_shape}
                          status={a.observable_status}
                          showStatus
                          size="md"
                        />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <p className="text-[13px] font-medium text-foreground truncate leading-tight">
                              {a.name}
                            </p>
                            {a.queue_paused && (
                              <span className="rounded bg-amber-500/20 px-1 py-0.25 text-[9px] font-semibold text-amber-600 dark:text-amber-300 shrink-0">
                                Pausado
                              </span>
                            )}
                            {(a.queued_count ?? 0) > 0 && (
                              <span className="rounded bg-accent/15 px-1 py-0.25 font-mono text-[9px] font-semibold text-accent shrink-0">
                                +{a.queued_count}
                              </span>
                            )}
                          </div>
                          <p
                            className={`text-[11px] truncate leading-tight mt-0.5 ${
                              activeStatusText ? "text-emerald-600 dark:text-emerald-400" : "text-muted"
                            }`}
                          >
                            {subtitle}
                          </p>
                        </div>
                      </button>

                      <div className="flex items-center gap-0.5 pr-1.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity shrink-0">
                        <button
                          type="button"
                          aria-label={`Renombrar agente ${a.name}`}
                          title="Renombrar bot"
                          onClick={(e) => {
                            e.stopPropagation();
                            void onRenameAgent(a);
                          }}
                          className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
                        >
                          <Pencil className="h-3 w-3" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          aria-label={`Eliminar agente ${a.name}`}
                          title="Eliminar bot"
                          onClick={(e) => {
                            e.stopPropagation();
                            void onDeleteAgent(a);
                          }}
                          className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 dark:hover:bg-red-500/10 transition-colors cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        )}

        {/* Hilos / Conversaciones */}
        {activeProject && (
          <section className="space-y-1.5">
            <div className="flex items-center justify-between gap-2 px-1">
              <div className="flex items-center gap-1.5">
                <h2 className="text-[11px] font-medium text-muted">Hilos</h2>
                <span className="text-[11px] font-mono text-muted">{conversations.length}</span>
              </div>
              {agents.length >= 1 && (
                <button
                  type="button"
                  aria-label="Nueva conversación"
                  title="Nueva conversación (1:1 o sala grupal)"
                  onClick={() => {
                    if (isMobile) onCloseMobile();
                    onOpenCreateConversationModal();
                  }}
                  className="rounded-md p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              )}
            </div>

            {conversations.length === 0 ? (
              <p className="px-2 py-1.5 text-xs text-muted">Sin conversaciones todavía.</p>
            ) : (
              <ul className="space-y-0.5">
                {conversations.map((c) => {
                  const selected = mainView === "chat" && activeConv?.id === c.id;
                  const participants = c.participant_agent_ids
                    .map((id) => agentsById[id])
                    .filter(Boolean);
                  const singleBot = c.type === "direct" ? participants[0] : null;

                  return (
                    <li
                      key={c.id}
                      className={`group flex items-center gap-1 rounded-xl transition-colors ${
                        selected
                          ? "bg-elevated text-foreground font-medium"
                          : "text-secondary hover:bg-elevated/60 hover:text-foreground"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          if (isMobile) onCloseMobile();
                          onSelectConversation(c);
                        }}
                        className="flex-1 min-w-0 flex items-center gap-2 px-2.5 py-2 text-left text-xs cursor-pointer"
                      >
                        {singleBot ? (
                          <BotAvatar
                            slug={singleBot.slug}
                            name={singleBot.name}
                            color={singleBot.avatar_color}
                            shape={singleBot.avatar_shape}
                            size="xs"
                          />
                        ) : (
                          <span className="inline-flex h-5 w-5 items-center justify-center rounded-md bg-surface border border-border-subtle text-muted shrink-0">
                            <Users className="h-3 w-3" aria-hidden="true" />
                          </span>
                        )}
                        <span className="truncate flex-1">{c.title}</span>
                        {c.type === "group" && (
                          <span className="rounded-md bg-surface border border-border-subtle px-1.5 py-0.5 text-[10px] text-muted shrink-0">
                            Grupal
                          </span>
                        )}
                      </button>

                      <div className="flex items-center gap-0.5 pr-1.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity shrink-0">
                        <button
                          type="button"
                          aria-label={`Renombrar conversación ${c.title}`}
                          title="Renombrar hilo"
                          onClick={(e) => {
                            e.stopPropagation();
                            void onRenameConversation(c);
                          }}
                          className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
                        >
                          <Pencil className="h-3 w-3" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          aria-label={`Eliminar conversación ${c.title}`}
                          title="Eliminar hilo"
                          onClick={(e) => {
                            e.stopPropagation();
                            void onDeleteConversation(c);
                          }}
                          className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 dark:hover:bg-red-500/10 transition-colors cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        )}
      </div>

      {/* Footer */}
      <div className="shrink-0 border-t border-border-subtle px-3.5 py-2.5 flex items-center justify-between text-xs text-muted">
        <span className="truncate text-[11px]">
          {activeProject ? activeProject.name : "Sin proyecto"}
        </span>
        <Link
          href="/login"
          className="inline-flex items-center gap-1 text-[11px] font-medium text-secondary hover:text-foreground transition-colors shrink-0"
        >
          <Lock className="h-3 w-3" aria-hidden="true" />
          <span>Auth</span>
        </Link>
      </div>
    </div>
  );

  return (
    <>
      {!collapsed && (
        <aside
          aria-label="Barra lateral del workspace"
          style={{ width: `${width}px` }}
          className="relative hidden lg:flex shrink-0 flex-col min-h-0 border-r border-border-subtle bg-surface"
        >
          {sidebarContent(false)}
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Redimensionar barra lateral"
            aria-valuemin={SIDEBAR_MIN_WIDTH}
            aria-valuemax={SIDEBAR_MAX_WIDTH}
            aria-valuenow={width}
            title="Arrastrá para cambiar el ancho de la barra lateral"
            onPointerDown={handleResizeStart}
            className={`absolute inset-y-0 -right-1 z-20 w-2 cursor-col-resize transition-colors ${
              isResizing ? "bg-accent/50" : "hover:bg-accent/30"
            }`}
          />
        </aside>
      )}

      {mobileOpen && (
        <div
          data-dialog-overlay="true"
          className="fixed inset-0 z-40 lg:hidden flex bg-black/60"
          onClick={onCloseMobile}
        >
          <aside
            aria-label="Barra lateral móvil"
            onClick={(e) => e.stopPropagation()}
            className="w-[280px] max-w-[85vw] h-full border-r border-border-subtle bg-surface shadow-2xl"
          >
            {sidebarContent(true)}
          </aside>
        </div>
      )}
    </>
  );
}
