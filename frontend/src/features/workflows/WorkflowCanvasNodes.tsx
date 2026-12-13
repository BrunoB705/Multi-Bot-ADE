"use client";

import { Handle, NodeProps, NodeResizer, Position } from "@xyflow/react";
import {
  AlertTriangle,
  Bell,
  Bot,
  Braces,
  CalendarClock,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Cpu,
  Eye,
  FileText,
  GitBranch,
  Globe,
  KeyRound,
  LayoutGrid,
  Loader2,
  MessageSquare,
  Play,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  SkipForward,
  StickyNote,
  Trash2,
  Type,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import { ReactNode, useEffect, useState } from "react";
import { BotAvatar } from "@/components/BotAvatar";
import { API_URL, WorkflowNodeRunItem } from "@/lib/api";
import { formatDurationMs } from "@/lib/datetime";
import {
  AgentNodeData,
  ApprovalNodeData,
  ConditionNodeData,
  ConditionOperator,
  OutputKind,
  OutputNodeData,
  ScheduleMode,
  StickyNoteColor,
  StickyNoteNodeData,
  TriggerKind,
  TriggerNodeData,
  useWorkflowCanvas,
} from "./types";

const CONTROL_FIELD =
  "nodrag nopan nowheel rounded-lg border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground placeholder:text-muted focus:border-accent focus:outline-none";

const STATUS_BADGE: Record<
  string,
  { label: string; className: string; icon: typeof CheckCircle2 }
> = {
  running: {
    label: "Ejecutando",
    className: "bg-sky-500/15 text-sky-400 border-sky-500/35",
    icon: Loader2,
  },
  awaiting_approval: {
    label: "Esperando aprobación",
    className: "bg-amber-500/15 text-amber-400 border-amber-500/40",
    icon: ShieldCheck,
  },
  completed: {
    label: "Listo",
    className: "bg-emerald-500/15 text-emerald-400 border-emerald-500/35",
    icon: CheckCircle2,
  },
  failed: {
    label: "Error",
    className: "bg-red-500/15 text-red-400 border-red-500/40",
    icon: XCircle,
  },
  skipped: {
    label: "Omitido",
    className: "bg-zinc-500/15 text-zinc-400 border-zinc-500/30",
    icon: SkipForward,
  },
};

function TextPortHandle({
  type,
  position,
  id,
  badge = "T",
  toneClass = "border-teal-400/70 bg-teal-950/90 text-teal-200",
  style,
}: {
  type: "source" | "target";
  position: Position;
  id?: string;
  badge?: string;
  toneClass?: string;
  style?: React.CSSProperties;
}) {
  return (
    <Handle
      type={type}
      position={position}
      id={id}
      style={{
        width: 22,
        height: 22,
        borderRadius: 9999,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        fontSize: 10,
        fontWeight: 700,
        fontFamily: "var(--font-mono)",
        ...style,
      }}
      className={`!border ${toneClass} shadow-md`}
    >
      <span className="pointer-events-none select-none leading-none">{badge}</span>
    </Handle>
  );
}

function NodeExecutionDrawer({ nodeRun }: { nodeRun?: WorkflowNodeRunItem }) {
  const [expanded, setExpanded] = useState(false);
  if (!nodeRun) return null;

  const hasText = Boolean(nodeRun.output_text || nodeRun.error_message);
  if (!hasText) return null;

  return (
    <div className="nodrag nopan mt-2 rounded-xl border border-border-subtle bg-canvas/80 text-[11px]">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 text-left text-secondary hover:text-foreground cursor-pointer"
      >
        <span className="truncate font-medium">
          {nodeRun.error_message ? "Error de ejecución" : "Último resultado"}
        </span>
        {expanded ? (
          <ChevronUp className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        ) : (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        )}
      </button>
      {expanded && (
        <div className="nowheel max-h-40 overflow-y-auto scrollbar-thin border-t border-border-subtle px-2.5 py-2 whitespace-pre-wrap break-words text-secondary leading-relaxed">
          {nodeRun.error_message || nodeRun.output_text}
        </div>
      )}
    </div>
  );
}

function NodeCardShell({
  nodeId,
  headerIcon,
  headerTitle,
  accentBorderClass,
  selected,
  nodeRun,
  isRunningLocally,
  children,
}: {
  nodeId: string;
  headerIcon: ReactNode;
  headerTitle: string;
  accentBorderClass: string;
  selected?: boolean;
  nodeRun?: WorkflowNodeRunItem;
  isRunningLocally?: boolean;
  children: ReactNode;
}) {
  const { deleteNode, onInspectNode, inspectedNodeId } = useWorkflowCanvas();
  const effectiveStatus = isRunningLocally ? "running" : nodeRun?.status;
  const badge = effectiveStatus ? STATUS_BADGE[effectiveStatus] : undefined;
  const BadgeIcon = badge?.icon;
  const durationLabel =
    typeof nodeRun?.metadata_json?.duration_ms === "number"
      ? formatDurationMs(nodeRun.metadata_json.duration_ms)
      : "";
  const attemptsCount =
    typeof nodeRun?.metadata_json?.attempts === "number" ? nodeRun.metadata_json.attempts : 1;
  const isInspected = inspectedNodeId === nodeId;

  return (
    <div className="group/node relative">
      {/* Encabezado externo sutil estilo OpenBot */}
      <div className="mb-1.5 flex items-center justify-between gap-2 px-1">
        <div className="flex items-center gap-1.5 min-w-0 flex-wrap text-[11px] font-medium text-secondary">
          <span className="text-muted">{headerIcon}</span>
          <span>{headerTitle}</span>
          {badge && BadgeIcon && (
            <span
              className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium ${badge.className}`}
            >
              <BadgeIcon
                className={`h-2.5 w-2.5 ${effectiveStatus === "running" ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>{badge.label}</span>
            </span>
          )}
          {durationLabel && (
            <span className="font-mono text-[10px] text-muted">{durationLabel}</span>
          )}
          {attemptsCount > 1 && (
            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[9.5px] text-amber-400">
              {attemptsCount}×
            </span>
          )}
        </div>
        <div className="flex items-center gap-0.5 shrink-0">
          {nodeRun && (
            <button
              type="button"
              aria-label={`Inspeccionar ejecución de ${headerTitle}`}
              title="Inspeccionar entrada, salida y métricas"
              onClick={(e) => {
                e.stopPropagation();
                onInspectNode(nodeId);
              }}
              className={`nodrag nopan rounded-md p-1 transition-all cursor-pointer ${
                isInspected
                  ? "bg-accent/20 text-accent opacity-100"
                  : "text-muted opacity-75 hover:opacity-100 hover:text-foreground hover:bg-surface"
              }`}
            >
              <Eye className="h-3 w-3" aria-hidden="true" />
            </button>
          )}
          <button
            type="button"
            aria-label={`Eliminar nodo ${headerTitle}`}
            title="Eliminar nodo"
            onClick={(e) => {
              e.stopPropagation();
              deleteNode(nodeId);
            }}
            className="nodrag nopan rounded-md p-1 text-muted opacity-0 group-hover/node:opacity-100 focus:opacity-100 hover:text-danger hover:bg-surface transition-all cursor-pointer"
          >
            <Trash2 className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Tarjeta principal */}
      <div
        className={`rounded-2xl border bg-surface/95 p-3 shadow-xl transition-all ${
          selected || isInspected
            ? "border-accent ring-2 ring-accent/30"
            : `${accentBorderClass} hover:border-border-strong`
        }`}
      >
        {children}
        <NodeExecutionDrawer nodeRun={nodeRun} />
      </div>
    </div>
  );
}

function ResilienceConfigSection({
  nodeId,
  maxRetries,
  retryDelaySeconds,
  timeoutSeconds,
  continueOnError,
}: {
  nodeId: string;
  maxRetries?: number;
  retryDelaySeconds?: number;
  timeoutSeconds?: number;
  continueOnError?: boolean;
}) {
  const { updateNodeData } = useWorkflowCanvas();
  const [open, setOpen] = useState(false);

  const retries = typeof maxRetries === "number" ? maxRetries : 0;
  const delay = typeof retryDelaySeconds === "number" ? retryDelaySeconds : 5;
  const timeout = typeof timeoutSeconds === "number" ? timeoutSeconds : 300;
  const hasCustom =
    retries > 0 ||
    (typeof timeoutSeconds === "number" && timeoutSeconds !== 300) ||
    Boolean(continueOnError);

  return (
    <div className="nodrag nopan rounded-xl border border-border-subtle/80 bg-elevated/40 text-[11px]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 text-left text-muted hover:text-foreground cursor-pointer"
      >
        <span className="inline-flex items-center gap-1.5 truncate">
          <ShieldAlert className="h-3 w-3 text-rose-400/90 shrink-0" aria-hidden="true" />
          <span>Resiliencia y errores</span>
          {hasCustom && (
            <span className="rounded bg-rose-500/15 px-1.5 py-0.25 font-mono text-[9.5px] text-rose-300">
              {retries > 0 ? `${retries}r` : ""}
              {timeout !== 300 ? ` ${timeout}s` : ""}
              {continueOnError ? " cont" : ""}
            </span>
          )}
        </span>
        {open ? (
          <ChevronUp className="h-3 w-3 shrink-0" aria-hidden="true" />
        ) : (
          <ChevronDown className="h-3 w-3 shrink-0" aria-hidden="true" />
        )}
      </button>

      {open && (
        <div className="border-t border-border-subtle/70 px-2.5 py-2 space-y-2">
          <div className="grid grid-cols-3 gap-1.5">
            <label className="space-y-0.5">
              <span className="block text-[10px] text-muted">Reintentos</span>
              <input
                type="number"
                min={0}
                max={3}
                aria-label="Reintentos máximos"
                value={retries}
                onChange={(e) =>
                  updateNodeData(nodeId, {
                    maxRetries: Math.max(0, Math.min(3, Number(e.target.value) || 0)),
                  })
                }
                className={`${CONTROL_FIELD} w-full py-1 px-1.5 font-mono text-[11px]`}
              />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-muted">Espera (s)</span>
              <input
                type="number"
                min={0}
                max={60}
                aria-label="Espera entre reintentos en segundos"
                value={delay}
                onChange={(e) =>
                  updateNodeData(nodeId, {
                    retryDelaySeconds: Math.max(0, Math.min(60, Number(e.target.value) || 0)),
                  })
                }
                className={`${CONTROL_FIELD} w-full py-1 px-1.5 font-mono text-[11px]`}
              />
            </label>
            <label className="space-y-0.5">
              <span className="block text-[10px] text-muted">Timeout (s)</span>
              <input
                type="number"
                min={5}
                max={900}
                aria-label="Timeout en segundos"
                value={timeout}
                onChange={(e) =>
                  updateNodeData(nodeId, {
                    timeoutSeconds: Math.max(5, Math.min(900, Number(e.target.value) || 300)),
                  })
                }
                className={`${CONTROL_FIELD} w-full py-1 px-1.5 font-mono text-[11px]`}
              />
            </label>
          </div>
          <label className="inline-flex items-center gap-1.5 text-[10.5px] text-secondary cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(continueOnError)}
              onChange={(e) => updateNodeData(nodeId, { continueOnError: e.target.checked })}
              className="rounded border-border-strong accent-rose-500"
            />
            <span>Continuar flujo si falla (sin rama &quot;!&quot;)</span>
          </label>
        </div>
      )}
    </div>
  );
}

function VariablePickerButton({
  nodeId,
  onInsert,
}: {
  nodeId: string;
  onInsert: (token: string) => void;
}) {
  const { getUpstreamNodes } = useWorkflowCanvas();
  const [open, setOpen] = useState(false);
  const upstream = getUpstreamNodes(nodeId);

  return (
    <div className="relative nodrag nopan">
      <button
        type="button"
        title="Insertar variable de contexto"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center justify-center rounded-md border border-border-subtle bg-elevated px-1.5 py-0.5 text-[11px] font-mono text-secondary hover:text-foreground hover:border-border-strong cursor-pointer"
      >
        <Braces className="h-3 w-3" aria-hidden="true" />
      </button>
      {open && (
        <div
          onClick={(e) => e.stopPropagation()}
          className="absolute right-0 bottom-full mb-1.5 z-40 w-56 rounded-xl border border-border-strong bg-elevated p-1.5 shadow-2xl space-y-0.5"
        >
          <p className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-muted">
            Insertar variable
          </p>
          {[
            { token: "{{input}}", desc: "Salida del paso anterior" },
            { token: "{{date}}", desc: "Fecha actual (YYYY-MM-DD)" },
            { token: "{{time}}", desc: "Hora actual (HH:MM)" },
            ...upstream.map((u) => ({
              token: `{{node.${u.id}}}`,
              desc: `Salida de ${u.label}`,
            })),
          ].map((item) => (
            <button
              key={item.token}
              type="button"
              onClick={() => {
                onInsert(item.token);
                setOpen(false);
              }}
              className="w-full rounded-lg px-2 py-1.5 text-left hover:bg-surface transition-colors cursor-pointer"
            >
              <div className="font-mono text-[11px] text-accent">{item.token}</div>
              <div className="text-[10px] text-muted truncate">{item.desc}</div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/* ========================================================================== */
/* 1. Trigger Node                                                            */
/* ========================================================================== */

const WEEKDAYS = [
  { id: 1, label: "L" },
  { id: 2, label: "M" },
  { id: 3, label: "X" },
  { id: 4, label: "J" },
  { id: 5, label: "V" },
  { id: 6, label: "S" },
  { id: 0, label: "D" },
];

export function TriggerNode({ id, data, selected }: NodeProps) {
  const d = (data || {}) as TriggerNodeData;
  const {
    updateNodeData,
    runFromTrigger,
    nodeRunsById,
    runningNodeId,
    isExecutingRun,
    activeWorkflowId,
    activeWorkflowWebhookEnabled,
    activeWorkflowHasWebhookToken,
    onRotateWebhookToken,
    onDisableWebhook,
  } = useWorkflowCanvas();
  const [issuedToken, setIssuedToken] = useState<string | null>(null);
  const [rotatingToken, setRotatingToken] = useState(false);
  const [copiedWebhook, setCopiedWebhook] = useState(false);

  const triggerKind: TriggerKind = (d.triggerKind as TriggerKind) || "schedule";
  const scheduleMode: ScheduleMode = (d.scheduleMode as ScheduleMode) || "daily";
  const intervalDays = typeof d.intervalDays === "number" ? d.intervalDays : 1;
  const intervalMinutes = typeof d.intervalMinutes === "number" ? d.intervalMinutes : 60;
  const timeOfDay = d.timeOfDay || "08:00";
  const daysOfWeek = Array.isArray(d.daysOfWeek) ? d.daysOfWeek : [1, 2, 3, 4, 5];
  const webhookUrl = activeWorkflowId
    ? `${API_URL}/api/v1/webhooks/workflows/${activeWorkflowId}`
    : "";

  return (
    <div className="w-[300px]">
      <NodeCardShell
        nodeId={id}
        headerIcon={<Zap className="h-3 w-3 text-amber-400" aria-hidden="true" />}
        headerTitle={d.label || "Activador"}
        accentBorderClass="border-amber-500/35"
        selected={selected}
        nodeRun={nodeRunsById[id]}
        isRunningLocally={runningNodeId === id}
      >
        <div className="space-y-2.5">
          <div className="flex items-center gap-2 rounded-xl border border-border-subtle bg-elevated/80 px-2.5 py-2">
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-amber-500/15 text-amber-400 shrink-0">
              {triggerKind === "schedule" ? (
                <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
              ) : triggerKind === "input" ? (
                <Type className="h-3.5 w-3.5" aria-hidden="true" />
              ) : triggerKind === "webhook" ? (
                <Globe className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </span>
            <select
              aria-label="Tipo de activador"
              value={triggerKind}
              onChange={(e) => updateNodeData(id, { triggerKind: e.target.value })}
              className="nodrag nopan flex-1 bg-transparent text-xs font-medium text-foreground focus:outline-none cursor-pointer"
            >
              <option value="schedule" className="bg-surface text-foreground">
                Programación
              </option>
              <option value="manual" className="bg-surface text-foreground">
                Manual
              </option>
              <option value="input" className="bg-surface text-foreground">
                Entrada de texto
              </option>
              <option value="webhook" className="bg-surface text-foreground">
                Webhook entrante
              </option>
            </select>
          </div>

          {triggerKind === "schedule" && (
            <div className="space-y-2 text-xs text-secondary">
              <div className="flex items-center gap-1.5">
                <select
                  aria-label="Frecuencia de programación"
                  value={scheduleMode}
                  onChange={(e) => updateNodeData(id, { scheduleMode: e.target.value })}
                  className={`${CONTROL_FIELD} flex-1`}
                >
                  <option value="daily">Cada N días</option>
                  <option value="weekly">Días de semana</option>
                  <option value="interval">Cada N minutos</option>
                  <option value="cron">Expresión cron</option>
                </select>
                {(scheduleMode === "daily" || scheduleMode === "weekly") && (
                  <input
                    type="time"
                    aria-label="Hora de ejecución"
                    value={timeOfDay}
                    onChange={(e) => updateNodeData(id, { timeOfDay: e.target.value })}
                    className={`${CONTROL_FIELD} w-[92px] font-mono`}
                  />
                )}
              </div>

              {scheduleMode === "daily" && (
                <div className="flex items-center gap-2 text-[11px] text-muted">
                  <span>Cada</span>
                  <input
                    type="number"
                    min={1}
                    max={365}
                    aria-label="Cantidad de días"
                    value={intervalDays}
                    onChange={(e) =>
                      updateNodeData(id, {
                        intervalDays: Math.max(1, Number(e.target.value) || 1),
                      })
                    }
                    className={`${CONTROL_FIELD} w-16 text-center font-mono`}
                  />
                  <span>{intervalDays === 1 ? "día" : "días"}</span>
                </div>
              )}

              {scheduleMode === "interval" && (
                <div className="flex items-center gap-2 text-[11px] text-muted">
                  <span>Repetir cada</span>
                  <input
                    type="number"
                    min={1}
                    max={10080}
                    aria-label="Minutos de intervalo"
                    value={intervalMinutes}
                    onChange={(e) =>
                      updateNodeData(id, {
                        intervalMinutes: Math.max(1, Number(e.target.value) || 1),
                      })
                    }
                    className={`${CONTROL_FIELD} w-20 text-center font-mono`}
                  />
                  <span>min</span>
                </div>
              )}

              {scheduleMode === "weekly" && (
                <div className="flex items-center gap-1">
                  {WEEKDAYS.map((day) => {
                    const active = daysOfWeek.includes(day.id);
                    return (
                      <button
                        key={day.id}
                        type="button"
                        onClick={() => {
                          const next = active
                            ? daysOfWeek.filter((v) => v !== day.id)
                            : [...daysOfWeek, day.id];
                          updateNodeData(id, { daysOfWeek: next.length ? next : [1] });
                        }}
                        className={`nodrag nopan h-6 flex-1 rounded-md border text-[10px] font-semibold transition-colors cursor-pointer ${
                          active
                            ? "border-amber-500/60 bg-amber-500/20 text-amber-300"
                            : "border-border-subtle bg-elevated text-muted hover:text-foreground"
                        }`}
                      >
                        {day.label}
                      </button>
                    );
                  })}
                </div>
              )}

              {scheduleMode === "cron" && (
                <input
                  type="text"
                  aria-label="Expresión cron"
                  value={d.cronExpression || "0 9 * * *"}
                  onChange={(e) => updateNodeData(id, { cronExpression: e.target.value })}
                  placeholder="0 9 * * *"
                  className={`${CONTROL_FIELD} w-full font-mono`}
                />
              )}
            </div>
          )}

          {triggerKind === "input" && (
            <textarea
              rows={3}
              aria-label="Texto de entrada inicial"
              value={d.inputText || ""}
              onChange={(e) => updateNodeData(id, { inputText: e.target.value })}
              placeholder="Escribí el texto o idea inicial para el flujo..."
              className={`${CONTROL_FIELD} w-full resize-none leading-relaxed`}
            />
          )}

          {triggerKind === "manual" && (
            <input
              type="text"
              aria-label="Contexto inicial opcional"
              value={d.payloadText || ""}
              onChange={(e) => updateNodeData(id, { payloadText: e.target.value })}
              placeholder="Contexto inicial opcional..."
              className={`${CONTROL_FIELD} w-full`}
            />
          )}

          {triggerKind === "webhook" && (
            <div className="nodrag nopan space-y-2 rounded-xl border border-border-subtle bg-elevated/50 p-2 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-secondary">
                  Estado:{" "}
                  <span
                    className={
                      activeWorkflowWebhookEnabled
                        ? "font-medium text-emerald-700 dark:text-emerald-400"
                        : "text-muted"
                    }
                  >
                    {activeWorkflowWebhookEnabled ? "Activo" : "Inactivo"}
                  </span>
                </span>
                {activeWorkflowWebhookEnabled && (
                  <button
                    type="button"
                    onClick={() => {
                      setIssuedToken(null);
                      void onDisableWebhook();
                    }}
                    className="text-[10px] font-medium text-rose-700 dark:text-rose-400 hover:underline cursor-pointer"
                  >
                    Desactivar
                  </button>
                )}
              </div>
              {webhookUrl && (
                <div className="flex items-center gap-1 rounded-lg border border-border-subtle bg-canvas px-2 py-1">
                  <span className="flex-1 truncate font-mono text-[10px] text-secondary">
                    POST {webhookUrl}
                  </span>
                  <button
                    type="button"
                    title="Copiar URL"
                    onClick={() => {
                      void navigator.clipboard?.writeText(webhookUrl);
                      setCopiedWebhook(true);
                      setTimeout(() => setCopiedWebhook(false), 1400);
                    }}
                    className="rounded p-0.5 text-muted hover:text-foreground cursor-pointer"
                  >
                    {copiedWebhook ? (
                      <Check className="h-3 w-3 text-emerald-400" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                  </button>
                </div>
              )}
              <button
                type="button"
                disabled={rotatingToken}
                onClick={async () => {
                  setRotatingToken(true);
                  try {
                    const res = await onRotateWebhookToken();
                    if (res?.token) setIssuedToken(res.token);
                  } finally {
                    setRotatingToken(false);
                  }
                }}
                className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-amber-600/40 bg-amber-500/15 px-2.5 py-1.5 text-[11px] font-semibold text-amber-900 hover:bg-amber-500/25 dark:border-amber-500/40 dark:text-amber-300 disabled:opacity-50 cursor-pointer"
              >
                <KeyRound className="h-3 w-3" aria-hidden="true" />
                <span>
                  {activeWorkflowHasWebhookToken ? "Rotar token secreto" : "Generar token y activar"}
                </span>
              </button>
              {issuedToken && (
                <div className="rounded-lg border border-emerald-600/40 bg-emerald-500/10 p-2 space-y-1">
                  <div className="flex items-center justify-between text-[10px] text-emerald-800 dark:text-emerald-300 font-semibold">
                    <span>Token (copialo ahora)</span>
                    <button
                      type="button"
                      onClick={() =>
                        void navigator.clipboard?.writeText(
                          `curl -X POST "${webhookUrl}" -H "Authorization: Bearer ${issuedToken}" -H "Content-Type: application/json" -d '{"evento":"ok"}'`
                        )
                      }
                      className="hover:underline cursor-pointer"
                    >
                      Copiar curl
                    </button>
                  </div>
                  <div className="break-all font-mono text-[10px] text-emerald-950 dark:text-emerald-200 select-all">
                    {issuedToken}
                  </div>
                </div>
              )}
            </div>
          )}

          <button
            type="button"
            disabled={isExecutingRun}
            onClick={() => runFromTrigger(id)}
            className="nodrag nopan w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-canvas hover:opacity-90 disabled:opacity-50 transition-opacity cursor-pointer"
          >
            <span>Ejecutar ahora</span>
            <Play className="h-3 w-3 fill-current" aria-hidden="true" />
          </button>
        </div>
      </NodeCardShell>

      <TextPortHandle type="source" position={Position.Right} />
    </div>
  );
}

/* ========================================================================== */
/* 2. Agent Node                                                              */
/* ========================================================================== */

export function AgentNode({ id, data, selected }: NodeProps) {
  const d = (data || {}) as AgentNodeData;
  const {
    agents,
    providers,
    routines,
    instructionFiles,
    loadingInstructionFiles,
    modelsByProvider,
    updateNodeData,
    runSingleNode,
    fetchProviderModels,
    refreshInstructionFiles,
    nodeRunsById,
    runningNodeId,
    isExecutingRun,
  } = useWorkflowCanvas();

  const selectedAgent = agents.find((a) => a.id === d.agentId) ?? null;
  const agentRoutines = selectedAgent
    ? routines.filter((r) => r.agent_id === selectedAgent.id)
    : [];
  const linkedInstructionPath = (d.instructionFilePath || "").trim();
  const linkedInstructionExists =
    !linkedInstructionPath ||
    loadingInstructionFiles ||
    instructionFiles.some((f) => f.path === linkedInstructionPath);
  const linkedDisplayName = linkedInstructionPath.replace(/^instrucciones\//, "");
  const effectiveProviderId =
    (d.providerConnectionId as string) || selectedAgent?.provider_connection_id || "";
  const effectiveProvider = providers.find((p) => p.id === effectiveProviderId) ?? null;
  const modelOptions = effectiveProviderId ? modelsByProvider[effectiveProviderId] ?? [] : [];
  const effectiveModelId = (d.modelOverride as string) || selectedAgent?.model_id || "";

  useEffect(() => {
    if (effectiveProviderId) {
      fetchProviderModels(effectiveProviderId);
    }
  }, [effectiveProviderId, fetchProviderModels]);

  return (
    <div className="w-[330px]">
      <TextPortHandle type="target" position={Position.Left} />

      <NodeCardShell
        nodeId={id}
        headerIcon={<Bot className="h-3 w-3 text-emerald-400" aria-hidden="true" />}
        headerTitle={d.label || "Agente"}
        accentBorderClass="border-emerald-500/35"
        selected={selected}
        nodeRun={nodeRunsById[id]}
        isRunningLocally={runningNodeId === id}
      >
        <div className="space-y-2.5">
          <div className="relative rounded-xl border border-border-subtle bg-elevated/60 p-2">
            <div className="mb-1.5 pb-1.5 border-b border-border-subtle/80 space-y-1.5">
              <div className="flex items-center gap-1">
                <select
                  aria-label="Vincular instrucción .md o cargar rutina"
                  value=""
                  onChange={(e) => {
                    const val = e.target.value;
                    if (val.startsWith("file:")) {
                      updateNodeData(id, { instructionFilePath: val.slice(5) });
                    } else if (val.startsWith("routine:")) {
                      const rid = val.slice(8);
                      const chosen = agentRoutines.find((r) => r.id === rid);
                      if (chosen) {
                        updateNodeData(id, { prompt: chosen.instruction });
                      }
                    }
                  }}
                  className="nodrag nopan min-w-0 flex-1 rounded-lg border border-border-subtle bg-surface px-2 py-1 text-[11px] text-secondary hover:border-border-strong focus:border-accent focus:outline-none cursor-pointer"
                >
                  <option value="">
                    {linkedInstructionPath
                      ? "Cambiar .md vinculado o cargar rutina..."
                      : "Vincular .md de Instrucciones o rutina..."}
                  </option>
                  {instructionFiles.length > 0 ? (
                    <optgroup label="Instrucciones (.md en vivo)">
                      {instructionFiles.map((f) => (
                        <option key={f.path} value={`file:${f.path}`}>
                          {f.path.replace(/^instrucciones\//, "")}
                        </option>
                      ))}
                    </optgroup>
                  ) : (
                    <option value="" disabled>
                      Sin archivos .md en instrucciones/
                    </option>
                  )}
                  {agentRoutines.length > 0 && (
                    <optgroup label="Rutinas del agente (copia)">
                      {agentRoutines.map((r) => (
                        <option key={r.id} value={`routine:${r.id}`}>
                          {r.name}
                        </option>
                      ))}
                    </optgroup>
                  )}
                </select>
                <button
                  type="button"
                  title="Actualizar lista de archivos en instrucciones/"
                  aria-label="Actualizar lista de instrucciones"
                  onClick={() => refreshInstructionFiles()}
                  disabled={loadingInstructionFiles}
                  className="nodrag nopan inline-flex items-center justify-center rounded-lg border border-border-subtle bg-surface p-1 text-muted hover:text-foreground hover:border-border-strong disabled:opacity-50 transition-colors cursor-pointer shrink-0"
                >
                  <RefreshCw
                    className={`h-3 w-3 ${loadingInstructionFiles ? "animate-spin" : ""}`}
                    aria-hidden="true"
                  />
                </button>
              </div>

              {linkedInstructionPath && (
                <div
                  title={
                    linkedInstructionExists
                      ? `Archivo vinculado (${linkedInstructionPath}): se lee actualizado en cada ejecución.`
                      : `No se encontró ${linkedInstructionPath} en la carpeta instrucciones/.`
                  }
                  className={`flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] ${
                    linkedInstructionExists
                      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : "border-amber-500/45 bg-amber-500/15 text-amber-800 dark:text-amber-300"
                  }`}
                >
                  {linkedInstructionExists ? (
                    <FileText className="h-3 w-3 shrink-0" aria-hidden="true" />
                  ) : (
                    <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                  )}
                  <span className="min-w-0 flex-1 truncate font-mono text-[10.5px]">
                    {linkedDisplayName}
                  </span>
                  <span
                    className={`shrink-0 rounded px-1 py-0.25 text-[9.5px] font-semibold uppercase tracking-wide ${
                      linkedInstructionExists ? "bg-emerald-500/15" : "bg-amber-500/20"
                    }`}
                  >
                    {linkedInstructionExists ? "En vivo" : "Faltante"}
                  </span>
                  <button
                    type="button"
                    aria-label="Desvincular archivo de instrucciones"
                    title="Desvincular archivo .md"
                    onClick={() => updateNodeData(id, { instructionFilePath: "" })}
                    className="nodrag nopan rounded p-0.5 hover:bg-black/10 dark:hover:bg-white/10 transition-colors cursor-pointer shrink-0"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </div>
              )}
            </div>
            <textarea
              rows={4}
              aria-label={
                linkedInstructionPath
                  ? "Instrucciones adicionales del agente"
                  : "Prompt del agente"
              }
              value={d.prompt || ""}
              onChange={(e) => updateNodeData(id, { prompt: e.target.value })}
              placeholder={
                linkedInstructionPath
                  ? "Instrucciones adicionales para este paso (opcional)..."
                  : "Escribí la instrucción para este agente..."
              }
              className="nodrag nopan nowheel w-full resize-none bg-transparent text-xs text-foreground placeholder:text-muted focus:outline-none leading-relaxed pr-6"
            />
            <div className="flex items-center justify-between pt-1">
              <label className="nodrag nopan inline-flex items-center gap-1.5 text-[10px] text-muted cursor-pointer">
                <input
                  type="checkbox"
                  checked={d.fastMode !== false}
                  onChange={(e) => updateNodeData(id, { fastMode: e.target.checked })}
                  className="rounded border-border-strong accent-emerald-500"
                />
                <span>Modo directo</span>
              </label>
              <VariablePickerButton
                nodeId={id}
                onInsert={(token) =>
                  updateNodeData(id, {
                    prompt: `${d.prompt || ""}${d.prompt ? " " : ""}${token}`,
                  })
                }
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            <div className="flex items-center gap-1.5 rounded-lg border border-border-subtle bg-elevated px-2 py-1 min-w-0">
              {selectedAgent ? (
                <BotAvatar
                  slug={selectedAgent.slug}
                  name={selectedAgent.name}
                  color={selectedAgent.avatar_color}
                  shape={selectedAgent.avatar_shape}
                  size="xs"
                />
              ) : (
                <Bot className="h-3.5 w-3.5 text-muted shrink-0" aria-hidden="true" />
              )}
              <select
                aria-label="Seleccionar agente"
                value={d.agentId || ""}
                onChange={(e) => {
                  const nextAgent = agents.find((a) => a.id === e.target.value);
                  updateNodeData(id, {
                    agentId: e.target.value,
                    providerConnectionId: nextAgent?.provider_connection_id || "",
                    modelOverride: "",
                  });
                }}
                className="nodrag nopan min-w-0 flex-1 bg-transparent text-[11px] font-medium text-foreground focus:outline-none cursor-pointer truncate"
              >
                <option value="" className="bg-surface text-muted">
                  Elegir agente...
                </option>
                {agents.map((ag) => (
                  <option key={ag.id} value={ag.id} className="bg-surface text-foreground">
                    {ag.name} (@{ag.slug})
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-1.5 rounded-lg border border-border-subtle bg-elevated px-2 py-1 min-w-0">
              <Cpu className="h-3.5 w-3.5 text-muted shrink-0" aria-hidden="true" />
              {modelOptions.length > 0 ? (
                <select
                  aria-label="Seleccionar modelo"
                  value={effectiveModelId}
                  onChange={(e) => updateNodeData(id, { modelOverride: e.target.value })}
                  className="nodrag nopan min-w-0 flex-1 bg-transparent text-[11px] text-secondary focus:outline-none cursor-pointer truncate"
                >
                  {selectedAgent?.model_id &&
                    !modelOptions.some((m) => m.id === selectedAgent.model_id) && (
                      <option value={selectedAgent.model_id} className="bg-surface text-foreground">
                        {selectedAgent.model_id}
                      </option>
                    )}
                  {modelOptions.map((m) => (
                    <option key={m.id} value={m.id} className="bg-surface text-foreground">
                      {effectiveProvider ? `${effectiveProvider.name} / ${m.id}` : m.id}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  type="text"
                  aria-label="Modelo del agente"
                  value={d.modelOverride || ""}
                  onChange={(e) => updateNodeData(id, { modelOverride: e.target.value })}
                  placeholder={selectedAgent?.model_id || "Modelo por defecto"}
                  className="nodrag nopan min-w-0 flex-1 bg-transparent text-[11px] text-secondary placeholder:text-muted focus:outline-none"
                />
              )}
            </div>
          </div>

          <ResilienceConfigSection
            nodeId={id}
            maxRetries={d.maxRetries}
            retryDelaySeconds={d.retryDelaySeconds}
            timeoutSeconds={d.timeoutSeconds}
            continueOnError={d.continueOnError}
          />

          <button
            type="button"
            disabled={isExecutingRun}
            onClick={() => runSingleNode(id)}
            className="nodrag nopan w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-canvas hover:opacity-90 disabled:opacity-50 transition-opacity cursor-pointer"
          >
            <span>Ejecutar paso</span>
            <Play className="h-3 w-3 fill-current" aria-hidden="true" />
          </button>
        </div>
      </NodeCardShell>

      <TextPortHandle type="source" position={Position.Right} style={{ top: "38%" }} />
      <TextPortHandle
        type="source"
        id="error"
        position={Position.Right}
        badge="!"
        toneClass="border-rose-400/80 bg-rose-950/90 text-rose-200"
        style={{ top: "74%" }}
      />
    </div>
  );
}

/* ========================================================================== */
/* 3. Condition Node                                                          */
/* ========================================================================== */

export function ConditionNode({ id, data, selected }: NodeProps) {
  const d = (data || {}) as ConditionNodeData;
  const { updateNodeData, runSingleNode, nodeRunsById, runningNodeId, isExecutingRun } =
    useWorkflowCanvas();

  const operator: ConditionOperator = (d.operator as ConditionOperator) || "contains";

  return (
    <div className="w-[285px]">
      <TextPortHandle type="target" position={Position.Left} />

      <NodeCardShell
        nodeId={id}
        headerIcon={<GitBranch className="h-3 w-3 text-violet-400" aria-hidden="true" />}
        headerTitle={d.label || "Condición"}
        accentBorderClass="border-violet-500/35"
        selected={selected}
        nodeRun={nodeRunsById[id]}
        isRunningLocally={runningNodeId === id}
      >
        <div className="space-y-2.5">
          <select
            aria-label="Operador de condición"
            value={operator}
            onChange={(e) => updateNodeData(id, { operator: e.target.value })}
            className={`${CONTROL_FIELD} w-full`}
          >
            <option value="contains">Contiene texto</option>
            <option value="not_contains">No contiene texto</option>
            <option value="equals">Es exactamente igual</option>
            <option value="not_empty">No está vacío</option>
            <option value="regex">Coincide con regex</option>
            <option value="number_lt">Número menor que (&lt;)</option>
            <option value="number_gt">Número mayor que (&gt;)</option>
          </select>

          {operator !== "not_empty" && (
            <input
              type="text"
              aria-label="Valor de comparación"
              value={d.value || ""}
              onChange={(e) => updateNodeData(id, { value: e.target.value })}
              placeholder={
                operator.startsWith("number_") ? "Ej. 500" : "Valor o patrón a evaluar..."
              }
              className={`${CONTROL_FIELD} w-full`}
            />
          )}

          <div className="flex items-center justify-between text-[11px] text-muted">
            <label className="nodrag nopan inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(d.caseSensitive)}
                onChange={(e) => updateNodeData(id, { caseSensitive: e.target.checked })}
                className="rounded border-border-strong accent-violet-500"
              />
              <span>Mayús./minús.</span>
            </label>
            <div className="flex items-center gap-2 font-mono text-[10px]">
              <span className="text-emerald-400">Sí ↗</span>
              <span className="text-rose-400">No ↘</span>
            </div>
          </div>

          <button
            type="button"
            disabled={isExecutingRun}
            onClick={() => runSingleNode(id)}
            className="nodrag nopan w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-canvas hover:opacity-90 disabled:opacity-50 transition-opacity cursor-pointer"
          >
            <span>Probar paso</span>
            <Play className="h-3 w-3 fill-current" aria-hidden="true" />
          </button>
        </div>
      </NodeCardShell>

      <TextPortHandle
        type="source"
        id="true"
        position={Position.Right}
        badge="Sí"
        toneClass="border-emerald-400/80 bg-emerald-950/90 text-emerald-200"
        style={{ top: "38%" }}
      />
      <TextPortHandle
        type="source"
        id="false"
        position={Position.Right}
        badge="No"
        toneClass="border-rose-400/80 bg-rose-950/90 text-rose-200"
        style={{ top: "70%" }}
      />
    </div>
  );
}

/* ========================================================================== */
/* 4. Approval Node                                                           */
/* ========================================================================== */

export function ApprovalNode({ id, data, selected }: NodeProps) {
  const d = (data || {}) as ApprovalNodeData;
  const { updateNodeData, decideApprovalNode, nodeRunsById, runningNodeId } = useWorkflowCanvas();
  const nodeRun = nodeRunsById[id];
  const isWaiting = nodeRun?.status === "awaiting_approval";

  return (
    <div className="w-[285px]">
      <TextPortHandle type="target" position={Position.Left} />

      <NodeCardShell
        nodeId={id}
        headerIcon={<ShieldCheck className="h-3 w-3 text-orange-400" aria-hidden="true" />}
        headerTitle={d.label || "Aprobación"}
        accentBorderClass="border-orange-500/35"
        selected={selected}
        nodeRun={nodeRun}
        isRunningLocally={runningNodeId === id}
      >
        <div className="space-y-2.5">
          <input
            type="text"
            aria-label="Título de aprobación"
            value={d.title || ""}
            onChange={(e) => updateNodeData(id, { title: e.target.value })}
            placeholder="Título de la revisión humana"
            className={`${CONTROL_FIELD} w-full font-medium`}
          />
          <textarea
            rows={2}
            aria-label="Instrucciones de revisión"
            value={d.instructions || ""}
            onChange={(e) => updateNodeData(id, { instructions: e.target.value })}
            placeholder="Qué debe revisar la persona antes de continuar..."
            className={`${CONTROL_FIELD} w-full resize-none leading-relaxed`}
          />

          {isWaiting ? (
            <div className="grid grid-cols-2 gap-2 pt-0.5">
              <button
                type="button"
                onClick={() => decideApprovalNode(id, true)}
                className="nodrag nopan inline-flex items-center justify-center gap-1 rounded-xl bg-emerald-500 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-400 transition-colors cursor-pointer"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Aprobar</span>
              </button>
              <button
                type="button"
                onClick={() => decideApprovalNode(id, false)}
                className="nodrag nopan inline-flex items-center justify-center gap-1 rounded-xl border border-danger/50 bg-red-500/15 px-3 py-2 text-xs font-semibold text-red-400 hover:bg-red-500/25 transition-colors cursor-pointer"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Rechazar</span>
              </button>
            </div>
          ) : (
            <p className="text-[11px] text-muted leading-snug">
              Pausa el flujo y envía una notificación a tu Bandeja Activa hasta que apruebes.
            </p>
          )}
        </div>
      </NodeCardShell>

      <TextPortHandle
        type="source"
        id="approved"
        position={Position.Right}
        badge="✓"
        toneClass="border-emerald-400/80 bg-emerald-950/90 text-emerald-200"
        style={{ top: "38%" }}
      />
      <TextPortHandle
        type="source"
        id="rejected"
        position={Position.Right}
        badge="✕"
        toneClass="border-rose-400/80 bg-rose-950/90 text-rose-200"
        style={{ top: "70%" }}
      />
    </div>
  );
}

/* ========================================================================== */
/* 5. Output Node                                                             */
/* ========================================================================== */

export function OutputNode({ id, data, selected }: NodeProps) {
  const d = (data || {}) as OutputNodeData;
  const { conversations, updateNodeData, runSingleNode, nodeRunsById, runningNodeId, isExecutingRun } =
    useWorkflowCanvas();

  const outputKind: OutputKind = (d.outputKind as OutputKind) || "notification";
  const OutputIcon =
    outputKind === "chat"
      ? MessageSquare
      : outputKind === "file"
        ? FileText
        : outputKind === "board_note"
          ? LayoutGrid
          : outputKind === "webhook"
            ? Globe
            : Bell;

  return (
    <div className="w-[300px]">
      <TextPortHandle type="target" position={Position.Left} />

      <NodeCardShell
        nodeId={id}
        headerIcon={<Send className="h-3 w-3 text-sky-400" aria-hidden="true" />}
        headerTitle={d.label || "Salida"}
        accentBorderClass="border-sky-500/35"
        selected={selected}
        nodeRun={nodeRunsById[id]}
        isRunningLocally={runningNodeId === id}
      >
        <div className="space-y-2.5">
          <div className="flex items-center gap-2 rounded-xl border border-border-subtle bg-elevated/80 px-2.5 py-2">
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 shrink-0">
              <OutputIcon className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
            <select
              aria-label="Canal de salida"
              value={outputKind}
              onChange={(e) => updateNodeData(id, { outputKind: e.target.value })}
              className="nodrag nopan flex-1 bg-transparent text-xs font-medium text-foreground focus:outline-none cursor-pointer"
            >
              <option value="notification" className="bg-surface text-foreground">
                Notificación
              </option>
              <option value="chat" className="bg-surface text-foreground">
                Sala de chat
              </option>
              <option value="file" className="bg-surface text-foreground">
                Archivo / Reporte
              </option>
              <option value="board_note" className="bg-surface text-foreground">
                Nota en Board
              </option>
              <option value="webhook" className="bg-surface text-foreground">
                Webhook saliente (POST)
              </option>
            </select>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[11px] text-muted shrink-0 w-10">Título</span>
            <input
              type="text"
              aria-label="Título de salida"
              value={d.title || ""}
              onChange={(e) => updateNodeData(id, { title: e.target.value })}
              placeholder="Título de la salida"
              className={`${CONTROL_FIELD} flex-1`}
            />
          </div>

          {outputKind === "chat" && (
            <select
              aria-label="Sala de chat destino"
              value={d.conversationId || ""}
              onChange={(e) => updateNodeData(id, { conversationId: e.target.value })}
              className={`${CONTROL_FIELD} w-full`}
            >
              <option value="">Última sala activa del proyecto</option>
              {conversations.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}
                </option>
              ))}
            </select>
          )}

          {outputKind === "file" && (
            <input
              type="text"
              aria-label="Ruta del archivo en sandbox"
              value={d.filePath || "reports/flujo-{{date}}.md"}
              onChange={(e) => updateNodeData(id, { filePath: e.target.value })}
              placeholder="reports/informe-{{date}}.md"
              className={`${CONTROL_FIELD} w-full font-mono text-[11px]`}
            />
          )}

          {outputKind === "board_note" && (
            <select
              aria-label="Tipo de nota en Board"
              value={d.boardKind || "progress"}
              onChange={(e) => updateNodeData(id, { boardKind: e.target.value })}
              className={`${CONTROL_FIELD} w-full`}
            >
              <option value="progress">Progress</option>
              <option value="finding">Finding</option>
              <option value="decision">Decision</option>
              <option value="blocker">Blocker</option>
            </select>
          )}

          {outputKind === "webhook" && (
            <input
              type="url"
              aria-label="URL destino del webhook"
              value={d.webhookUrl || ""}
              onChange={(e) => updateNodeData(id, { webhookUrl: e.target.value })}
              placeholder="https://api.ejemplo.com/webhook"
              className={`${CONTROL_FIELD} w-full font-mono text-[11px]`}
            />
          )}

          <div className="relative flex items-start gap-1.5 rounded-xl border border-border-subtle bg-elevated/50 px-2.5 py-2">
            <textarea
              rows={2}
              aria-label="Plantilla de salida"
              value={d.template || ""}
              onChange={(e) => updateNodeData(id, { template: e.target.value })}
              placeholder="Vacío: envía la entrada"
              className="nodrag nopan nowheel flex-1 resize-none bg-transparent text-xs text-foreground placeholder:text-muted focus:outline-none leading-relaxed"
            />
            <VariablePickerButton
              nodeId={id}
              onInsert={(token) =>
                updateNodeData(id, {
                  template: `${d.template || ""}${d.template ? " " : ""}${token}`,
                })
              }
            />
          </div>

          <ResilienceConfigSection
            nodeId={id}
            maxRetries={d.maxRetries}
            retryDelaySeconds={d.retryDelaySeconds}
            timeoutSeconds={d.timeoutSeconds}
            continueOnError={d.continueOnError}
          />

          <button
            type="button"
            disabled={isExecutingRun}
            onClick={() => runSingleNode(id)}
            className="nodrag nopan w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-canvas hover:opacity-90 disabled:opacity-50 transition-opacity cursor-pointer"
          >
            <span>Ejecutar</span>
            <Play className="h-3 w-3 fill-current" aria-hidden="true" />
          </button>
        </div>
      </NodeCardShell>

      <TextPortHandle
        type="source"
        id="error"
        position={Position.Right}
        badge="!"
        toneClass="border-rose-400/80 bg-rose-950/90 text-rose-200"
        style={{ top: "74%" }}
      />
    </div>
  );
}

/* ========================================================================== */
/* 6. Sticky Note Node (Libre sobre el lienzo)                                */
/* ========================================================================== */

const STICKY_THEMES: Record<
  StickyNoteColor,
  { container: string; dot: string; text: string }
> = {
  amber: {
    container: "bg-amber-300/95 border-amber-400 text-amber-950",
    dot: "bg-amber-400",
    text: "placeholder:text-amber-900/50",
  },
  sky: {
    container: "bg-sky-300/95 border-sky-400 text-sky-950",
    dot: "bg-sky-400",
    text: "placeholder:text-sky-900/50",
  },
  emerald: {
    container: "bg-emerald-300/95 border-emerald-400 text-emerald-950",
    dot: "bg-emerald-400",
    text: "placeholder:text-emerald-900/50",
  },
  rose: {
    container: "bg-rose-300/95 border-rose-400 text-rose-950",
    dot: "bg-rose-400",
    text: "placeholder:text-rose-900/50",
  },
  violet: {
    container: "bg-violet-300/95 border-violet-400 text-violet-950",
    dot: "bg-violet-400",
    text: "placeholder:text-violet-900/50",
  },
};

export function StickyNoteNode({ id, data, selected }: NodeProps) {
  const d = (data || {}) as StickyNoteNodeData;
  const { updateNodeData, deleteNode } = useWorkflowCanvas();
  const color: StickyNoteColor = (d.color as StickyNoteColor) || "amber";
  const palette = STICKY_THEMES[color] ?? STICKY_THEMES.amber;

  return (
    <div
      className={`group/note relative h-full w-full min-w-[200px] min-h-[140px] rounded-2xl border p-3 shadow-xl flex flex-col ${palette.container} ${
        selected ? "ring-2 ring-accent" : ""
      }`}
    >
      <NodeResizer
        minWidth={200}
        minHeight={140}
        isVisible={selected}
        lineClassName="!border-accent"
        handleClassName="!h-2.5 !w-2.5 !rounded-sm !bg-accent !border-surface"
      />

      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold opacity-80">
          <StickyNote className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Nota</span>
        </div>

        <div className="nodrag nopan flex items-center gap-1">
          {(Object.keys(STICKY_THEMES) as StickyNoteColor[]).map((c) => (
            <button
              key={c}
              type="button"
              aria-label={`Color ${c}`}
              onClick={() => updateNodeData(id, { color: c })}
              className={`h-3.5 w-3.5 rounded-full border border-black/25 transition-transform cursor-pointer ${
                STICKY_THEMES[c].dot
              } ${color === c ? "scale-125 ring-1 ring-black/60" : "opacity-75 hover:opacity-100"}`}
            />
          ))}
          <button
            type="button"
            aria-label="Eliminar nota adhesiva"
            onClick={() => deleteNode(id)}
            className="ml-1 rounded p-0.5 opacity-60 hover:opacity-100 hover:bg-black/10 cursor-pointer"
          >
            <Trash2 className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
      </div>

      <textarea
        aria-label="Contenido de nota adhesiva"
        value={d.text || ""}
        onChange={(e) => updateNodeData(id, { text: e.target.value })}
        placeholder="Escribí apuntes, ideas o recordatorios sobre el flujo..."
        className={`nodrag nopan nowheel flex-1 w-full resize-none bg-transparent text-xs font-medium leading-relaxed focus:outline-none ${palette.text}`}
      />
    </div>
  );
}

export const WORKFLOW_NODE_TYPES = {
  trigger: TriggerNode,
  agent: AgentNode,
  condition: ConditionNode,
  approval: ApprovalNode,
  output: OutputNode,
  note: StickyNoteNode,
};
