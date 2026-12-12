"use client";

import { ChevronDown, ChevronUp, Reply, StopCircle, UserPlus, Users, Wrench } from "lucide-react";
import { RefObject, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { ChatMarkdown } from "@/components/ChatMarkdown";
import {
  formatDayDivider,
  formatMessageFullTimestamp,
  formatMessageTime,
  getLocalDayKey,
} from "@/lib/datetime";
import {
  ActivityRunSummary,
  AgentProfile,
  ApprovalItem,
  ChatMessage,
  Conversation,
} from "@/lib/api";

interface EditorialChatThreadProps {
  activeConv: Conversation | null;
  visibleMessagesWithSteps: Array<{ message: ChatMessage; steps: ChatMessage[] }>;
  messagesById: Record<string, ChatMessage>;
  agentsById: Record<string, AgentProfile>;
  toolExecutionsByRunId?: Record<string, ActivityRunSummary["tool_executions"]>;
  activeParticipants: AgentProfile[];
  agentSlugs: string[];
  activeConvInviteApprovals: ApprovalItem[];
  thinkingParticipants: AgentProfile[];
  collapsedMsgIds: Record<string, boolean>;
  expandedStepRunIds: Record<string, boolean>;
  hasActiveConv: boolean;
  onToggleCollapse: (msgId: string) => void;
  onToggleSteps: (runId: string) => void;
  onReplyToMessage: (msg: ChatMessage) => void;
  onDecideApproval: (appr: ApprovalItem, decision: "approved" | "rejected") => Promise<void>;
  onStopChain: () => Promise<void>;
  messagesEndRef: RefObject<HTMLDivElement | null>;
}

export function EditorialChatThread({
  activeConv,
  visibleMessagesWithSteps,
  messagesById,
  agentsById,
  toolExecutionsByRunId = {},
  activeParticipants,
  agentSlugs,
  activeConvInviteApprovals,
  thinkingParticipants,
  collapsedMsgIds,
  expandedStepRunIds,
  hasActiveConv,
  onToggleCollapse,
  onToggleSteps,
  onReplyToMessage,
  onDecideApproval,
  onStopChain,
  messagesEndRef,
}: EditorialChatThreadProps) {
  const [collapsedToolsIds, setCollapsedToolsIds] = useState<Record<string, boolean>>({});
  const isEmpty =
    visibleMessagesWithSteps.length === 0 &&
    activeConvInviteApprovals.length === 0 &&
    thinkingParticipants.length === 0;

  return (
    <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin">
      <div className="max-w-3xl mx-auto w-full px-4 sm:px-6 py-6 space-y-6">
        {isEmpty && (
          <div className="py-12 flex flex-col items-center text-center space-y-3">
            {activeConv && activeParticipants.length > 0 ? (
              <>
                <div className="flex items-center -space-x-2">
                  {activeParticipants.slice(0, 4).map((ag) => (
                    <BotAvatar
                      key={ag.id}
                      slug={ag.slug}
                      name={ag.name}
                      color={ag.avatar_color}
                      shape={ag.avatar_shape}
                      size="lg"
                      ringed
                    />
                  ))}
                </div>
                <div className="space-y-1 max-w-md">
                  <h2 className="text-base font-semibold text-foreground">{activeConv.title}</h2>
                  <p className="text-xs text-muted leading-relaxed">
                    {activeConv.type === "group"
                      ? `Sala grupal con ${activeParticipants
                          .map((a) => `@${a.slug}`)
                          .join(", ")}. Escribí una consigna o usá @slug para dirigir turnos.`
                      : `Conversación directa con ${activeParticipants[0].name} (@${activeParticipants[0].slug}). Escribí abajo para empezar.`}
                  </p>
                </div>
              </>
            ) : (
              <>
                <span className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-border-subtle bg-surface text-muted">
                  <Users className="h-5 w-5" aria-hidden="true" />
                </span>
                <div className="space-y-1 max-w-md">
                  <h2 className="text-base font-semibold text-foreground">
                    {hasActiveConv ? activeConv?.title : "Seleccioná un bot o hilo"}
                  </h2>
                  <p className="text-xs text-muted leading-relaxed">
                    Elegí un bot desde la barra lateral o creá una nueva conversación para empezar.
                  </p>
                </div>
              </>
            )}
          </div>
        )}

        {visibleMessagesWithSteps.map(({ message: m, steps }, idx) => {
          const currentDayKey = getLocalDayKey(m.created_at);
          const prevDayKey =
            idx > 0 ? getLocalDayKey(visibleMessagesWithSteps[idx - 1].message.created_at) : "";
          const dayLabel =
            currentDayKey && currentDayKey !== prevDayKey ? formatDayDivider(m.created_at) : "";
          const timeLabel = formatMessageTime(m.created_at);
          const fullTimeTitle = formatMessageFullTimestamp(m.created_at);

          const dayDivider = dayLabel ? (
            <div
              role="separator"
              aria-label={`Mensajes del ${dayLabel}`}
              className="flex items-center gap-3 py-1"
            >
              <div className="h-px flex-1 bg-border-subtle/70" />
              <span className="rounded-full border border-border-subtle bg-surface/80 px-2.5 py-0.5 text-[10px] font-medium text-muted">
                {dayLabel}
              </span>
              <div className="h-px flex-1 bg-border-subtle/70" />
            </div>
          ) : null;

          if (m.sender_type === "system") {
            return (
              <div key={m.id} className="space-y-4">
                {dayDivider}
                <div
                  role="status"
                  className="mx-auto max-w-xl rounded-xl border border-border-subtle bg-surface/80 px-3.5 py-2 text-center text-xs text-secondary space-y-1"
                >
                  <div>{m.content}</div>
                  {timeLabel && (
                    <time
                      dateTime={m.created_at}
                      title={fullTimeTitle}
                      className="block font-mono text-[10px] text-muted"
                    >
                      {timeLabel}
                    </time>
                  )}
                </div>
              </div>
            );
          }

          const senderAgent = m.sender_id ? agentsById[m.sender_id] : null;
          const isCollapsed = Boolean(collapsedMsgIds[m.id]);
          const runId =
            typeof m.metadata_json?.run_id === "string" ? m.metadata_json.run_id : m.id;
          const stepsExpanded = Boolean(expandedStepRunIds[runId]);
          const quotedMsg = m.reply_to_message_id ? messagesById[m.reply_to_message_id] : null;
          const quotedAuthor = quotedMsg
            ? quotedMsg.sender_type === "user"
              ? "vos"
              : `@${agentsById[quotedMsg.sender_id || ""]?.slug || "agente"}`
            : null;

          if (m.sender_type === "user") {
            return (
              <div key={m.id} className="space-y-4">
                {dayDivider}
                <div className="flex flex-col items-end">
                  <div className="max-w-[85%] sm:max-w-[76%] rounded-2xl bg-user-bubble border border-border-subtle/70 px-4 py-2.5 text-sm text-foreground space-y-1.5">
                    {quotedMsg && (
                      <div className="border-l-2 border-border-strong pl-2.5 text-xs text-muted">
                        <span className="font-mono font-medium text-secondary">
                          {quotedAuthor}
                          {quotedMsg.sequence ? ` #${quotedMsg.sequence}` : ""}:
                        </span>{" "}
                        <span className="line-clamp-1">{quotedMsg.content}</span>
                      </div>
                    )}
                    <ChatMarkdown content={m.content} agentSlugs={agentSlugs} />
                  </div>
                  {timeLabel && (
                    <time
                      dateTime={m.created_at}
                      title={fullTimeTitle}
                      className="mt-1 px-1 font-mono text-[10px] text-muted"
                    >
                      {timeLabel}
                    </time>
                  )}
                </div>
              </div>
            );
          }

          if (m.message_type === "progress_ack" && senderAgent) {
            return (
              <div key={m.id} className="space-y-4">
                {dayDivider}
                <div className="flex items-start gap-2.5 pl-1 text-xs text-muted italic">
                  <BotAvatar
                    slug={senderAgent.slug}
                    name={senderAgent.name}
                    color={senderAgent.avatar_color}
                    shape={senderAgent.avatar_shape}
                    size="xs"
                    className="mt-0.5"
                  />
                  <div className="min-w-0 flex-1 space-y-1">
                    <span className="font-mono text-[11px] not-italic text-secondary">
                      @{senderAgent.slug}
                    </span>{" "}
                    <span>{m.content}</span>
                    {timeLabel && (
                      <time
                        dateTime={m.created_at}
                        title={fullTimeTitle}
                        className="ml-2 font-mono text-[10px] not-italic text-muted"
                      >
                        {timeLabel}
                      </time>
                    )}
                  </div>
                </div>
              </div>
            );
          }

          return (
            <div key={m.id} className="space-y-4">
              {dayDivider}
              <article className="group space-y-2">
                {senderAgent ? (
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <BotAvatar
                        slug={senderAgent.slug}
                        name={senderAgent.name}
                        color={senderAgent.avatar_color}
                        shape={senderAgent.avatar_shape}
                        status={m.isStreaming ? "working" : undefined}
                        size="sm"
                      />
                      <span className="text-[13px] font-semibold text-foreground truncate">
                        {senderAgent.name}
                      </span>
                      <span className="font-mono text-[11px] text-muted truncate">
                        @{senderAgent.slug}
                      </span>
                      {m.sequence ? (
                        <span className="font-mono text-[10px] text-muted">#{m.sequence}</span>
                      ) : null}
                      {timeLabel && (
                        <time
                          dateTime={m.created_at}
                          title={fullTimeTitle}
                          className="font-mono text-[10px] text-muted shrink-0"
                        >
                          {timeLabel}
                        </time>
                      )}
                      {m.isStreaming && (
                        <span className="inline-flex items-center gap-1 rounded-full border border-border-subtle bg-surface px-2 py-0.5 text-[10px] font-medium text-secondary animate-pulse">
                          escribiendo...
                        </span>
                      )}
                    </div>

                    <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                      <button
                        type="button"
                        aria-expanded={!isCollapsed}
                        aria-label={isCollapsed ? "Expandir mensaje" : "Minimizar mensaje"}
                        title={isCollapsed ? "Expandir mensaje" : "Minimizar mensaje"}
                        onClick={() => onToggleCollapse(m.id)}
                        className="inline-flex items-center justify-center rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
                      >
                        {isCollapsed ? (
                          <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                      </button>
                      <button
                        type="button"
                        aria-label={`Responder a @${senderAgent.slug}`}
                        title={`Responder a @${senderAgent.slug}`}
                        onClick={() => onReplyToMessage(m)}
                        className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
                      >
                        <Reply className="h-3 w-3" aria-hidden="true" />
                        <span>Responder</span>
                      </button>
                    </div>
                  </div>
                ) : timeLabel ? (
                  <div className="flex items-center justify-between gap-2 pl-8">
                    <time
                      dateTime={m.created_at}
                      title={fullTimeTitle}
                      className="font-mono text-[10px] text-muted"
                    >
                      {timeLabel}
                    </time>
                  </div>
                ) : null}

              <div className="pl-8 space-y-2">
                {(() => {
                  const runTools = toolExecutionsByRunId[runId] ?? [];
                  if (runTools.length === 0 || isCollapsed) return null;
                  const areToolsCollapsed = Boolean(collapsedToolsIds[m.id]);
                  return (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() =>
                          setCollapsedToolsIds((prev) => ({
                            ...prev,
                            [m.id]: !prev[m.id],
                          }))
                        }
                        aria-expanded={!areToolsCollapsed}
                        aria-label={areToolsCollapsed ? "Expandir tools" : "Minimizar tools"}
                        title={areToolsCollapsed ? "Expandir tools" : "Minimizar tools"}
                        className="inline-flex items-center gap-1 rounded px-1 py-0.5 text-[10px] font-medium text-muted hover:bg-surface hover:text-foreground transition-colors"
                      >
                        <Wrench className="h-3 w-3" aria-hidden="true" />
                        <span>Tools ({runTools.length})</span>
                        {areToolsCollapsed ? (
                          <ChevronDown className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <ChevronUp className="h-3 w-3" aria-hidden="true" />
                        )}
                      </button>
                      {!areToolsCollapsed &&
                        runTools.map((te) => {
                          const isErr =
                            te.status === "failed" || te.status === "permission_denied";
                          return (
                            <span
                              key={te.id}
                              title={`${te.tool} · ${te.status}${
                                te.duration_ms !== null ? ` · ${te.duration_ms}ms` : ""
                              }`}
                              className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[10px] ${
                                isErr
                                  ? "border-red-300/60 bg-red-50/70 text-red-700 dark:border-red-500/35 dark:bg-red-500/10 dark:text-red-300"
                                  : "border-border-subtle bg-surface text-secondary"
                              }`}
                            >
                              <span>{te.tool}</span>
                              {te.duration_ms !== null && (
                                <span className="text-muted">{te.duration_ms}ms</span>
                              )}
                            </span>
                          );
                        })}
                    </div>
                  );
                })()}

                {quotedMsg && (
                  <div className="border-l-2 border-border-strong pl-3 py-0.5 text-xs text-muted">
                    <span className="font-mono font-medium text-secondary">
                      {quotedAuthor}
                      {quotedMsg.sequence ? ` #${quotedMsg.sequence}` : ""}:
                    </span>{" "}
                    <span className="line-clamp-1">{quotedMsg.content}</span>
                  </div>
                )}

                {steps.length > 0 && !isCollapsed && (
                  <div>
                    <button
                      type="button"
                      onClick={() => onToggleSteps(runId)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-border-subtle bg-surface px-2.5 py-1 text-[11px] font-medium text-muted hover:text-foreground hover:border-border-strong transition-colors cursor-pointer"
                    >
                      {stepsExpanded ? (
                        <ChevronUp className="h-3 w-3" aria-hidden="true" />
                      ) : (
                        <ChevronDown className="h-3 w-3" aria-hidden="true" />
                      )}
                      <span>
                        {stepsExpanded
                          ? `Ocultar ${steps.length} paso(s) intermedio(s)`
                          : `Ver ${steps.length} paso(s) intermedio(s)`}
                      </span>
                    </button>
                    {stepsExpanded && (
                      <div className="mt-2 space-y-1.5 rounded-xl border border-border-subtle bg-surface/70 p-3 text-xs text-muted italic">
                        {steps.map((st) => (
                          <p key={st.id} className="whitespace-pre-wrap">
                            {st.content}
                          </p>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {isCollapsed ? (
                  <p className="line-clamp-2 text-xs text-muted">{m.content}</p>
                ) : (
                  <div className="text-[14px] leading-relaxed text-foreground">
                    <ChatMarkdown content={m.content} agentSlugs={agentSlugs} />
                  </div>
                )}
              </div>
            </article>
            </div>
          );
        })}

        {activeConvInviteApprovals.map((appr) => {
          const args = appr.redacted_args_json || {};
          const targetSlug = typeof args.agent_slug === "string" ? args.agent_slug : "agente";
          const targetName = typeof args.agent_name === "string" ? args.agent_name : targetSlug;
          const reason =
            typeof args.reason === "string"
              ? args.reason
              : "Solicita sumarlo a esta conversación.";
          const requester = agentsById[appr.agent_id];
          return (
            <div
              key={appr.id}
              role="region"
              aria-label={`Solicitud para sumar a @${targetSlug}`}
              className="rounded-2xl border border-border-strong bg-surface p-4 space-y-2.5"
            >
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-foreground">
                {requester ? (
                  <BotAvatar
                    slug={requester.slug}
                    name={requester.name}
                    color={requester.avatar_color}
                    shape={requester.avatar_shape}
                    size="xs"
                  />
                ) : (
                  <UserPlus className="h-4 w-4 text-muted shrink-0" aria-hidden="true" />
                )}
                <span>
                  {requester ? `@${requester.slug}` : "Un agente"} quiere sumar a{" "}
                  <span className="font-mono">@{targetSlug}</span> ({targetName}) a esta
                  conversación
                </span>
              </div>
              <p className="text-xs text-secondary leading-relaxed">{reason}</p>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void onDecideApproval(appr, "approved")}
                  className="rounded-xl bg-accent px-3.5 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                >
                  Aprobar y sumar
                </button>
                <button
                  type="button"
                  onClick={() => void onDecideApproval(appr, "rejected")}
                  className="rounded-xl border border-border-strong bg-elevated px-3.5 py-1.5 text-xs font-medium text-secondary hover:text-foreground transition-colors cursor-pointer"
                >
                  Rechazar
                </button>
              </div>
            </div>
          );
        })}

        {thinkingParticipants.length > 0 && (() => {
          const primaryAgent = thinkingParticipants[0];
          const isSingle = thinkingParticipants.length === 1;
          const statusVerb =
            isSingle && primaryAgent.observable_status === "working"
              ? "trabajando"
              : "escribiendo";

          return (
            <div
              aria-live="polite"
              className="flex flex-wrap items-center gap-2.5 py-1 text-xs text-muted"
            >
              <div className="flex items-center -space-x-1.5">
                {thinkingParticipants.slice(0, 3).map((ag) => (
                  <BotAvatar
                    key={ag.id}
                    slug={ag.slug}
                    name={ag.name}
                    color={ag.avatar_color}
                    shape={ag.avatar_shape}
                    status={ag.observable_status}
                    size="sm"
                    ringed
                  />
                ))}
              </div>
              {isSingle ? (
                <span>
                  <strong className="font-medium text-foreground">{primaryAgent.name}</strong>{" "}
                  <span className="font-mono text-muted">@{primaryAgent.slug}</span> está{" "}
                  {statusVerb}
                </span>
              ) : (
                <span>
                  {thinkingParticipants.map((ag) => `@${ag.slug}`).join(", ")} están escribiendo
                </span>
              )}
              <span className="inline-flex items-center gap-1" aria-hidden="true">
                <span className="ai-typing-dot" />
                <span className="ai-typing-dot" />
                <span className="ai-typing-dot" />
              </span>
              <button
                type="button"
                onClick={() => void onStopChain()}
                className="ml-auto inline-flex items-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/40 dark:bg-red-500/10 px-2.5 py-1 text-xs font-medium text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer"
              >
                <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Detener charla</span>
              </button>
            </div>
          );
        })()}

        <div ref={messagesEndRef} />
      </div>
    </div>
  );
}
