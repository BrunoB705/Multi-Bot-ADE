"use client";

import { ArrowUp, Cpu, FileIcon, GitBranch, Minimize2, Paperclip, Reply, Slash, X } from "lucide-react";
import { ClipboardEvent, DragEvent, FormEvent, KeyboardEvent, RefObject, useRef, useState } from "react";
import { QuickAgentModelsBar } from "@/components/QuickAgentModelsBar";
import { getAgentColor } from "@/lib/agentColors";
import {
  AgentProfile,
  ChatMessage,
  Conversation,
  ConversationContextStatus,
  MessageAttachment,
  Project,
  ProviderItem,
} from "@/lib/api";
import { MentionSegment } from "@/lib/mentions";
import { QuickCommand } from "@/lib/quickCommands";

interface UnifiedChatComposerProps {
  activeConv: Conversation | null;
  activeProject: Project | null;
  activeParticipants: AgentProfile[];
  providers: ProviderItem[];
  agentsById: Record<string, AgentProfile>;
  draftMsg: string;
  draftSegments: MentionSegment[];
  replyToMsg: ChatMessage | null;
  routingHint: string | null;
  matchingSlashCommands: QuickCommand[];
  slashSelectedIdx: number;
  quickCommandsCount: number;
  showQuickModels: boolean;
  chatInputRef: RefObject<HTMLInputElement | null>;
  chatHighlightRef: RefObject<HTMLDivElement | null>;
  onDraftChange: (next: string) => void;
  onKeyDown: (e: KeyboardEvent<HTMLInputElement>) => void;
  onSubmit: (e: FormEvent) => void;
  onApplyQuickCommand: (cmd: QuickCommand) => void;
  onHoverSlashIdx: (idx: number) => void;
  onClearReply: () => void;
  onOpenQuickCommands: () => void;
  onToggleQuickModels: () => void;
  onCloseQuickModels: () => void;
  onAgentUpdated: (updated: AgentProfile) => void;
  onError: (msg: string | null) => void;
  onInsertMention: (token: string) => void;
  contextStatus?: ConversationContextStatus | null;
  compactingContext?: boolean;
  onCompactContext?: () => void;
  attachments?: MessageAttachment[];
  uploadingAttachment?: boolean;
  onUploadFiles?: (files: FileList | File[]) => void;
  onRemoveAttachment?: (path: string) => void;
}

export function UnifiedChatComposer({
  activeConv,
  activeProject,
  activeParticipants,
  providers,
  agentsById,
  draftMsg,
  draftSegments,
  replyToMsg,
  routingHint,
  matchingSlashCommands,
  slashSelectedIdx,
  quickCommandsCount,
  showQuickModels,
  chatInputRef,
  chatHighlightRef,
  onDraftChange,
  onKeyDown,
  onSubmit,
  onApplyQuickCommand,
  onHoverSlashIdx,
  onClearReply,
  onOpenQuickCommands,
  onToggleQuickModels,
  onCloseQuickModels,
  onAgentUpdated,
  onError,
  onInsertMention,
  contextStatus,
  compactingContext = false,
  onCompactContext,
  attachments = [],
  uploadingAttachment = false,
  onUploadFiles,
  onRemoveAttachment,
}: UnifiedChatComposerProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragOver, setDragOver] = useState(false);

  function handleDragOver(e: DragEvent<HTMLFormElement>) {
    if (!onUploadFiles || !activeConv) return;
    e.preventDefault();
    setDragOver(true);
  }

  function handleDragLeave() {
    setDragOver(false);
  }

  function handleDrop(e: DragEvent<HTMLFormElement>) {
    setDragOver(false);
    if (!onUploadFiles || !activeConv) return;
    if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
      e.preventDefault();
      onUploadFiles(e.dataTransfer.files);
    }
  }

  function handlePaste(e: ClipboardEvent<HTMLInputElement>) {
    if (!onUploadFiles || !activeConv) return;
    const files = e.clipboardData?.files;
    if (files && files.length > 0) {
      e.preventDefault();
      onUploadFiles(files);
    }
  }
  const singleBot =
    activeConv?.type === "direct" && activeParticipants.length === 1
      ? activeParticipants[0]
      : null;
  const singleProvider = singleBot?.provider_connection_id
    ? providers.find((p) => p.id === singleBot.provider_connection_id)
    : null;
  const isSingleCli =
    singleProvider?.provider_type === "opencode_cli" ||
    singleProvider?.provider_type === "gemini_acp" ||
    singleProvider?.provider_type === "antigravity_acp";

  return (
    <div className="shrink-0 w-full">
      <div className="max-w-3xl mx-auto w-full px-4 sm:px-6 pb-3.5 pt-2 space-y-2 relative">
        {matchingSlashCommands.length > 0 && activeConv && (
          <div
            role="listbox"
            aria-label="Sugerencias de comandos rápidos"
            className="rounded-xl border border-border-strong bg-elevated p-1.5 shadow-xl space-y-0.5 max-h-52 overflow-y-auto scrollbar-thin"
          >
            <div className="px-2 py-1 text-[11px] font-medium text-muted flex items-center justify-between">
              <span>Comandos rápidos (Enter o Tab para insertar)</span>
              <span>Esc para cerrar</span>
            </div>
            {matchingSlashCommands.map((cmd, idx) => {
              const active = idx === slashSelectedIdx;
              return (
                <button
                  key={cmd.id}
                  type="button"
                  role="option"
                  aria-selected={active}
                  onMouseEnter={() => onHoverSlashIdx(idx)}
                  onClick={() => onApplyQuickCommand(cmd)}
                  className={`w-full text-left rounded-lg px-2.5 py-1.5 text-xs flex items-center justify-between gap-2 transition-colors cursor-pointer ${
                    active ? "bg-surface text-foreground" : "text-secondary hover:bg-surface/60"
                  }`}
                >
                  <div className="min-w-0">
                    <span className="font-mono font-semibold text-foreground">
                      /{cmd.command}
                    </span>{" "}
                    <span className="text-muted">— {cmd.description}</span>
                  </div>
                  {cmd.preferredSlug && (
                    <span className="font-mono text-[11px] text-muted shrink-0">
                      @{cmd.preferredSlug}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}

        {routingHint && (
          <p
            role="status"
            className="rounded-xl border border-amber-200 bg-amber-50 dark:border-amber-500/35 dark:bg-amber-500/10 px-3 py-2 text-xs font-medium text-amber-800 dark:text-amber-300"
          >
            {routingHint}
          </p>
        )}

        {activeProject && activeConv && showQuickModels && (
          <QuickAgentModelsBar
            projectId={activeProject.id}
            participants={activeParticipants}
            providers={providers}
            onAgentUpdated={onAgentUpdated}
            onClose={onCloseQuickModels}
            onError={onError}
          />
        )}

        <form
          onSubmit={onSubmit}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`rounded-2xl border bg-surface shadow-xs transition-colors overflow-hidden ${
            dragOver
              ? "border-accent ring-2 ring-accent/25"
              : "border-border-strong focus-within:border-foreground/30"
          }`}
        >
          {attachments.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 border-b border-border-subtle bg-elevated/50 px-3 py-2">
              {attachments.map((att) => (
                <span
                  key={att.path}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface px-2 py-1 text-[11px] text-foreground"
                >
                  <FileIcon className="h-3 w-3 text-accent shrink-0" aria-hidden="true" />
                  <span className="max-w-[160px] truncate font-medium">{att.name}</span>
                  {onRemoveAttachment && (
                    <button
                      type="button"
                      aria-label={`Quitar adjunto ${att.name}`}
                      onClick={() => onRemoveAttachment(att.path)}
                      className="text-muted hover:text-foreground cursor-pointer"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                </span>
              ))}
            </div>
          )}
          {replyToMsg && (
            <div className="flex items-center justify-between gap-2 border-b border-border-subtle bg-elevated/60 px-3.5 py-2 text-xs">
              <div className="min-w-0 flex items-center gap-1.5">
                <Reply className="h-3.5 w-3.5 text-muted shrink-0" aria-hidden="true" />
                <span className="font-mono font-semibold text-foreground shrink-0">
                  {replyToMsg.sender_type === "user"
                    ? "vos"
                    : `@${agentsById[replyToMsg.sender_id || ""]?.slug || "agente"}`}
                  {replyToMsg.sequence ? ` #${replyToMsg.sequence}` : ""}:
                </span>
                <span className="truncate text-secondary">{replyToMsg.content}</span>
              </div>
              <button
                type="button"
                aria-label="Cancelar respuesta citada"
                onClick={onClearReply}
                className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer shrink-0"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          )}

          {/* Input con resaltado de @menciones */}
          <div className="relative min-h-[50px]">
            {draftMsg && (
              <div
                ref={chatHighlightRef}
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 flex items-center px-4 py-3 text-sm whitespace-pre overflow-hidden"
              >
                {draftSegments.map((seg, idx) =>
                  seg.type === "mention" ? (
                    <span
                      key={idx}
                      className={`underline decoration-current/50 underline-offset-2 ${
                        getAgentColor(seg.slug).text
                      }`}
                    >
                      {seg.value}
                    </span>
                  ) : (
                    <span key={idx} className="text-foreground">
                      {seg.value}
                    </span>
                  )
                )}
              </div>
            )}
            <input
              ref={chatInputRef}
              aria-label="Mensaje para el agente"
              value={draftMsg}
              onChange={(e) => {
                onDraftChange(e.target.value);
                if (chatHighlightRef.current) {
                  chatHighlightRef.current.scrollLeft = e.currentTarget.scrollLeft;
                }
              }}
              onKeyDown={onKeyDown}
              onPaste={handlePaste}
              onScroll={(e) => {
                if (chatHighlightRef.current) {
                  chatHighlightRef.current.scrollLeft = e.currentTarget.scrollLeft;
                }
              }}
              placeholder={
                activeConv?.type === "group"
                  ? "Escribí usando @slug para dirigir el turno o / para comandos..."
                  : "Escribí lo que quieras. @ menciones, / comandos"
              }
              disabled={!activeConv}
              className={`relative w-full min-h-[50px] bg-transparent px-4 py-3 text-sm placeholder:text-muted focus:outline-none disabled:opacity-50 ${
                draftMsg
                  ? "text-transparent caret-foreground selection:bg-accent/30"
                  : "text-foreground"
              }`}
            />
          </div>

          {/* Barra inferior integrada */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle/70 px-3 py-2 bg-surface">
            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
              {onUploadFiles && (
                <>
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      if (e.target.files && e.target.files.length > 0) {
                        onUploadFiles(e.target.files);
                        e.target.value = "";
                      }
                    }}
                  />
                  <button
                    type="button"
                    disabled={!activeConv || uploadingAttachment}
                    onClick={() => fileInputRef.current?.click()}
                    title="Adjuntar archivo al sandbox (o arrastrá / pegá)"
                    aria-label="Adjuntar archivo"
                    className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-muted hover:text-foreground hover:bg-elevated disabled:opacity-40 transition-colors cursor-pointer shrink-0"
                  >
                    <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{uploadingAttachment ? "Subiendo..." : "Adjuntar"}</span>
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={onOpenQuickCommands}
                title="Abrir comandos rápidos"
                className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
              >
                <Slash className="h-3 w-3" aria-hidden="true" />
                <span>Comandos</span>
                <span className="font-mono text-[11px] opacity-75">{quickCommandsCount}</span>
              </button>

              {activeConv?.type === "group" && activeParticipants.length > 0 && (
                <>
                  <span className="h-3.5 w-px bg-border-subtle mx-0.5" aria-hidden="true" />
                  <button
                    type="button"
                    onClick={() => onInsertMention("@todos")}
                    className="rounded-full border border-border-strong bg-elevated px-2 py-0.5 font-mono text-[11px] font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer"
                  >
                    @todos
                  </button>
                  {activeParticipants.slice(0, 5).map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      onClick={() => onInsertMention(`@${a.slug}`)}
                      className="rounded-full border border-border-subtle bg-elevated/60 px-2 py-0.5 font-mono text-[11px] text-secondary hover:text-foreground hover:border-border-strong transition-colors cursor-pointer"
                    >
                      @{a.slug}
                    </button>
                  ))}
                </>
              )}
            </div>

            <div className="flex items-center gap-2 shrink-0 ml-auto">
              {activeConv && activeParticipants.length > 0 && (
                <button
                  type="button"
                  onClick={onToggleQuickModels}
                  title="Cambiar modelo o proveedor rápidamente"
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs transition-colors cursor-pointer ${
                    showQuickModels
                      ? "bg-elevated text-foreground border border-border-strong"
                      : "text-muted hover:text-foreground hover:bg-elevated"
                  }`}
                >
                  <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="max-w-[160px] truncate">
                    {singleBot ? singleBot.model_id : `Modelos (${activeParticipants.length})`}
                  </span>
                  {isSingleCli && (
                    <span className="rounded border border-border-strong bg-elevated px-1 py-0.25 font-mono text-[10px] text-foreground">
                      CLI
                    </span>
                  )}
                </button>
              )}

              <button
                type="submit"
                aria-label="Enviar"
                disabled={!activeConv || !draftMsg.trim()}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-accent text-accent-foreground hover:bg-accent-hover disabled:opacity-35 transition-colors cursor-pointer"
              >
                <ArrowUp className="h-4 w-4" aria-hidden="true" />
                <span className="sr-only">Enviar</span>
              </button>
            </div>
          </div>
        </form>

        {/* Footer discreto debajo del composer */}
        <div className="flex items-center justify-between gap-3 px-1 text-[11px] text-muted">
          <div className="min-w-0 flex items-center gap-2 truncate">
            {activeProject?.git_repo_url ? (
              <span className="inline-flex items-center gap-1.5 truncate">
                <GitBranch className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span className="font-mono truncate">
                  {activeProject.git_default_branch || "main"}
                </span>
                <span className="truncate opacity-75 hidden sm:inline">
                  · {activeProject.git_repo_url}
                </span>
              </span>
            ) : (
              <span>Workspace local</span>
            )}
            {contextStatus && (
              <span
                title={`~${contextStatus.estimated_tokens.toLocaleString()} / ${contextStatus.context_window_tokens.toLocaleString()} tokens (${contextStatus.unsummarized_messages} msgs sin resumir)`}
                className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.25 font-mono text-[10px] ${
                  contextStatus.usage_percent >= 85
                    ? "border-red-500/40 bg-red-500/10 text-red-600 dark:text-red-300"
                    : contextStatus.usage_percent >= 60
                      ? "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
                      : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                }`}
              >
                <span>{contextStatus.usage_percent.toFixed(0)}% ctx</span>
                {onCompactContext && (
                  <button
                    type="button"
                    disabled={compactingContext}
                    onClick={onCompactContext}
                    title="Compactar historial y rotar sesión CLI"
                    className="inline-flex items-center gap-0.5 font-sans font-medium underline hover:opacity-80 disabled:opacity-40 cursor-pointer ml-1"
                  >
                    <Minimize2 className="h-2.5 w-2.5" aria-hidden="true" />
                    <span>{compactingContext ? "..." : "Compactar"}</span>
                  </button>
                )}
              </span>
            )}
          </div>
          <span className="shrink-0 hidden sm:inline">
            Enter para enviar · @slug para mencionar
          </span>
        </div>
      </div>
    </div>
  );
}
