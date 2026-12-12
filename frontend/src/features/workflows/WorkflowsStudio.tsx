"use client";

import {
  addEdge,
  Background,
  BackgroundVariant,
  Connection,
  Edge,
  MarkerType,
  MiniMap,
  Node,
  OnConnect,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Copy,
  Download,
  GitBranch,
  Hand,
  History,
  LayoutGrid,
  Loader2,
  Map as MapIcon,
  Maximize2,
  Minus,
  MousePointer2,
  Pause,
  Pencil,
  Play,
  Plus,
  Send,
  ShieldCheck,
  Square,
  StickyNote,
  Trash2,
  Upload,
  X,
  Zap,
} from "lucide-react";
import { ChangeEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useDialog } from "@/components/ThemedDialog";
import {
  AgentProfile,
  apiFetch,
  Conversation,
  ProviderItem,
  ProviderModelItem,
  RoutineItem,
  SandboxFileItem,
  WorkflowGraph,
  WorkflowItem,
  WorkflowNodeRunItem,
  WorkflowRunItem,
  WorkflowTemplateItem,
} from "@/lib/api";
import { WORKFLOW_NODE_TYPES } from "./WorkflowCanvasNodes";
import { WorkflowEdge } from "./WorkflowEdge";
import { WorkflowTemplatesGallery } from "./WorkflowTemplatesGallery";
import { WorkflowCanvasContext, WorkflowNodeKind } from "./types";
import { formatDurationMs } from "@/lib/datetime";

interface WorkflowsStudioProps {
  projectId: string;
  agents: AgentProfile[];
  conversations: Conversation[];
  providers: ProviderItem[];
  onRefreshProject: () => Promise<void>;
  onError: (msg: string | null) => void;
}

const EDGE_TYPES = { workflow: WorkflowEdge };

const RUN_STATUS_META: Record<string, { label: string; dot: string }> = {
  queued: { label: "En cola", dot: "bg-sky-400" },
  running: { label: "Ejecutando", dot: "bg-sky-400 animate-pulse" },
  awaiting_approval: { label: "Esperando aprobación", dot: "bg-amber-400 animate-pulse" },
  completed: { label: "Completado", dot: "bg-emerald-400" },
  failed: { label: "Con error", dot: "bg-red-400" },
  cancelled: { label: "Cancelado", dot: "bg-zinc-400" },
};

function toRfNodes(rawNodes: WorkflowGraph["nodes"] | undefined): Node[] {
  if (!Array.isArray(rawNodes)) return [];
  return rawNodes.map((n) => ({
    id: String(n.id),
    type: String(n.type || "agent"),
    position: n.position || { x: 100, y: 120 },
    data: { ...(n.data || {}) },
    ...(n.style ? { style: n.style as React.CSSProperties } : {}),
    ...(typeof n.width === "number" ? { width: n.width } : {}),
    ...(typeof n.height === "number" ? { height: n.height } : {}),
  }));
}

function toRfEdges(rawEdges: WorkflowGraph["edges"] | undefined): Edge[] {
  if (!Array.isArray(rawEdges)) return [];
  return rawEdges.map((e) => ({
    id: String(e.id),
    source: String(e.source),
    target: String(e.target),
    sourceHandle: e.sourceHandle ?? undefined,
    targetHandle: e.targetHandle ?? undefined,
    type: "workflow",
    markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
  }));
}

function serializeGraph(nodes: Node[], edges: Edge[]): WorkflowGraph {
  return {
    nodes: nodes.map((n) => ({
      id: n.id,
      type: n.type || "agent",
      position: {
        x: Math.round(n.position.x),
        y: Math.round(n.position.y),
      },
      data: (n.data || {}) as Record<string, unknown>,
      ...(n.type === "note" && (n.width || n.height || n.style)
        ? {
            width: n.width ?? (typeof n.style?.width === "number" ? n.style.width : 240),
            height: n.height ?? (typeof n.style?.height === "number" ? n.style.height : 170),
            style: n.style as Record<string, unknown> | undefined,
          }
        : {}),
    })),
    edges: edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      ...(e.sourceHandle ? { sourceHandle: e.sourceHandle } : {}),
      ...(e.targetHandle ? { targetHandle: e.targetHandle } : {}),
      type: "workflow",
    })),
  };
}

function makeDefaultNodeData(
  kind: WorkflowNodeKind,
  agents: AgentProfile[],
  conversations: Conversation[]
): Record<string, unknown> {
  const firstAgent = agents[0];
  const firstConv = conversations[0];
  switch (kind) {
    case "trigger":
      return {
        label: "Activador",
        triggerKind: "schedule",
        scheduleMode: "daily",
        intervalDays: 1,
        intervalMinutes: 60,
        timeOfDay: "08:00",
        daysOfWeek: [1, 2, 3, 4, 5],
        cronExpression: "0 8 * * *",
        timezone: "UTC",
        inputText: "",
        payloadText: "",
      };
    case "agent":
      return {
        label: "Agente",
        agentId: firstAgent?.id || "",
        modelOverride: "",
        providerConnectionId: firstAgent?.provider_connection_id || "",
        fastMode: true,
        prompt: "",
        instructionFilePath: "",
      };
    case "condition":
      return {
        label: "Condición",
        operator: "contains",
        value: "",
        caseSensitive: false,
      };
    case "approval":
      return {
        label: "Aprobación",
        title: "Revisar antes de continuar",
        instructions: "",
      };
    case "output":
      return {
        label: "Salida",
        outputKind: "notification",
        title: "Resultado del flujo",
        template: "",
        conversationId: firstConv?.id || "",
        filePath: "reports/flujo-{{date}}.md",
        boardKind: "progress",
      };
    case "note":
      return {
        text: "",
        color: "amber",
      };
  }
}

export function WorkflowsStudio(props: WorkflowsStudioProps) {
  return (
    <ReactFlowProvider>
      <WorkflowsStudioInner {...props} />
    </ReactFlowProvider>
  );
}

function WorkflowsStudioInner({
  projectId,
  agents,
  conversations,
  providers,
  onRefreshProject,
  onError,
}: WorkflowsStudioProps) {
  const { confirm, prompt } = useDialog();
  const reactFlow = useReactFlow();

  const [workflows, setWorkflows] = useState<WorkflowItem[]>([]);
  const [templates, setTemplates] = useState<WorkflowTemplateItem[]>([]);
  const [routines, setRoutines] = useState<RoutineItem[]>([]);
  const [instructionFiles, setInstructionFiles] = useState<SandboxFileItem[]>([]);
  const [loadingInstructionFiles, setLoadingInstructionFiles] = useState(false);
  const [loading, setLoading] = useState(true);
  const [openTabIds, setOpenTabIds] = useState<string[]>([]);
  const [activeWorkflowId, setActiveWorkflowId] = useState<string | null>(null);
  const [showGallery, setShowGallery] = useState(false);
  const [creatingTemplateKey, setCreatingTemplateKey] = useState<string | null>(null);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  const [saveState, setSaveState] = useState<"saved" | "saving" | "dirty">("saved");
  const [interactionTool, setInteractionTool] = useState<"select" | "pan">("pan");
  const [showMinimap, setShowMinimap] = useState(false);
  const [zoomPct, setZoomPct] = useState(100);

  const [showAllMenu, setShowAllMenu] = useState(false);
  const [showAddMenu, setShowAddMenu] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [runsHistory, setRunsHistory] = useState<WorkflowRunItem[]>([]);

  const [activeRun, setActiveRun] = useState<WorkflowRunItem | null>(null);
  const [runningNodeId, setRunningNodeId] = useState<string | null>(null);
  const [inspectedNodeId, setInspectedNodeId] = useState<string | null>(null);
  const [copiedBlock, setCopiedBlock] = useState<string | null>(null);
  const [showRawMeta, setShowRawMeta] = useState(false);
  const [modelsByProvider, setModelsByProvider] = useState<Record<string, ProviderModelItem[]>>(
    {}
  );
  const [toastMsg, setToastMsg] = useState<string | null>(null);

  const loadedWorkflowIdRef = useRef<string | null>(null);
  const suppressSaveRef = useRef(false);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestNodesRef = useRef<Node[]>(nodes);
  const latestEdgesRef = useRef<Edge[]>(edges);
  const lastRunStatusRef = useRef<string | null>(null);
  const allMenuRef = useRef<HTMLDivElement | null>(null);
  const historyMenuRef = useRef<HTMLDivElement | null>(null);
  const addMenuRef = useRef<HTMLDivElement | null>(null);
  const importInputRef = useRef<HTMLInputElement | null>(null);

  latestNodesRef.current = nodes;
  latestEdgesRef.current = edges;

  // Light dismiss (cerrar al hacer click fuera o presionar Escape)
  useEffect(() => {
    if (!showAddMenu && !showAllMenu && !showHistory) return;
    const handlePointerDown = (ev: PointerEvent) => {
      const target = ev.target as HTMLElement | null;
      if (!target) return;
      if (showAddMenu && addMenuRef.current && !addMenuRef.current.contains(target)) {
        setShowAddMenu(false);
      }
      if (showAllMenu && allMenuRef.current && !allMenuRef.current.contains(target)) {
        setShowAllMenu(false);
      }
      if (showHistory && historyMenuRef.current && !historyMenuRef.current.contains(target)) {
        setShowHistory(false);
      }
    };
    const handleKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        setShowAddMenu(false);
        setShowAllMenu(false);
        setShowHistory(false);
      }
    };
    document.addEventListener("pointerdown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [showAddMenu, showAllMenu, showHistory]);

  const activeWorkflow = useMemo(
    () => workflows.find((w) => w.id === activeWorkflowId) ?? null,
    [workflows, activeWorkflowId]
  );

  const showToast = useCallback((msg: string) => {
    setToastMsg(msg);
    setTimeout(() => {
      setToastMsg((prev) => (prev === msg ? null : prev));
    }, 4000);
  }, []);

  const fetchProviderModels = useCallback(
    async (providerId: string) => {
      if (!providerId || modelsByProvider[providerId] !== undefined) return;
      try {
        const list = await apiFetch<ProviderModelItem[]>(
          `/api/v1/projects/${projectId}/providers/${providerId}/models`
        );
        setModelsByProvider((prev) => ({ ...prev, [providerId]: list }));
      } catch {
        setModelsByProvider((prev) => ({ ...prev, [providerId]: [] }));
      }
    },
    [projectId, modelsByProvider]
  );

  const filterMarkdownInstructions = useCallback((files: SandboxFileItem[]): SandboxFileItem[] => {
    return files.filter((f) => {
      const ext = (f.extension || "").toLowerCase();
      return ext === ".md" || ext === ".markdown";
    });
  }, []);

  const refreshInstructionFiles = useCallback(async () => {
    setLoadingInstructionFiles(true);
    try {
      const list = await apiFetch<SandboxFileItem[]>(
        `/api/v1/projects/${projectId}/files?folder=instrucciones`
      );
      setInstructionFiles(filterMarkdownInstructions(list));
    } catch {
      // Silencioso: no interrumpir la edición del flujo si falla el refresco puntual
    } finally {
      setLoadingInstructionFiles(false);
    }
  }, [projectId, filterMarkdownInstructions]);

  const loadInitialData = useCallback(async () => {
    setLoading(true);
    try {
      const [wfList, tplList, routineList, instrList] = await Promise.all([
        apiFetch<WorkflowItem[]>(`/api/v1/projects/${projectId}/workflows`),
        apiFetch<WorkflowTemplateItem[]>(`/api/v1/projects/${projectId}/workflows/templates`),
        apiFetch<RoutineItem[]>(`/api/v1/projects/${projectId}/routines`).catch(() => []),
        apiFetch<SandboxFileItem[]>(
          `/api/v1/projects/${projectId}/files?folder=instrucciones`
        ).catch(() => []),
      ]);
      setWorkflows(wfList);
      setTemplates(tplList);
      setRoutines(routineList);
      setInstructionFiles(filterMarkdownInstructions(instrList));
      if (wfList.length > 0) {
        setActiveWorkflowId((curr) =>
          curr && wfList.some((w) => w.id === curr) ? curr : wfList[0].id
        );
        setOpenTabIds((prev) => {
          const valid = prev.filter((id) => wfList.some((w) => w.id === id));
          return valid.length > 0 ? valid : [wfList[0].id];
        });
        setShowGallery(false);
      } else {
        setActiveWorkflowId(null);
        setOpenTabIds([]);
        setShowGallery(true);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudieron cargar los flujos de trabajo");
    } finally {
      setLoading(false);
    }
  }, [projectId, onError, filterMarkdownInstructions]);

  useEffect(() => {
    loadedWorkflowIdRef.current = null;
    void loadInitialData();
  }, [loadInitialData]);

  // Cargar grafo en el lienzo cuando cambia el flujo activo
  useEffect(() => {
    if (!activeWorkflow) {
      loadedWorkflowIdRef.current = null;
      return;
    }
    if (loadedWorkflowIdRef.current === activeWorkflow.id) return;
    loadedWorkflowIdRef.current = activeWorkflow.id;
    suppressSaveRef.current = true;
    setNodes(toRfNodes(activeWorkflow.graph_json?.nodes));
    setEdges(toRfEdges(activeWorkflow.graph_json?.edges));
    setActiveRun(activeWorkflow.latest_run ?? null);
    setInspectedNodeId(null);
    setShowRawMeta(false);
    lastRunStatusRef.current = activeWorkflow.latest_run?.status ?? null;
    setSaveState("saved");
    setTimeout(() => {
      suppressSaveRef.current = false;
      try {
        reactFlow.fitView({ padding: 0.28, maxZoom: 1.05, duration: 220 });
      } catch {
        // Ignorar si aún no montó el viewport
      }
    }, 40);
  }, [activeWorkflow, setNodes, setEdges, reactFlow]);

  const persistGraphNow = useCallback(
    async (workflowId: string, curNodes: Node[], curEdges: Edge[]) => {
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
      setSaveState("saving");
      try {
        const graph = serializeGraph(curNodes, curEdges);
        const updated = await apiFetch<WorkflowItem>(
          `/api/v1/projects/${projectId}/workflows/${workflowId}`,
          {
            method: "PATCH",
            body: JSON.stringify({ graph_json: graph }),
          }
        );
        setWorkflows((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
        setSaveState("saved");
      } catch (err) {
        setSaveState("dirty");
        onError(err instanceof Error ? err.message : "No se pudo guardar el flujo");
      }
    },
    [projectId, onError]
  );

  // Autosave con debounce al editar nodos/conexiones
  useEffect(() => {
    if (!activeWorkflowId || showGallery || suppressSaveRef.current) return;
    if (loadedWorkflowIdRef.current !== activeWorkflowId) return;
    setSaveState("dirty");
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    const targetId = activeWorkflowId;
    saveTimerRef.current = setTimeout(() => {
      void persistGraphNow(targetId, latestNodesRef.current, latestEdgesRef.current);
    }, 700);
    return () => {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    };
  }, [nodes, edges, activeWorkflowId, showGallery, persistGraphNow]);

  // Polling mientras haya una corrida activa
  const isRunActive = Boolean(
    activeRun &&
      (activeRun.status === "queued" ||
        activeRun.status === "running" ||
        activeRun.status === "awaiting_approval")
  );

  useEffect(() => {
    if (!activeWorkflowId || !activeRun || !isRunActive) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const updatedRun = await apiFetch<WorkflowRunItem>(
          `/api/v1/projects/${projectId}/workflows/${activeWorkflowId}/runs/${activeRun.id}`
        );
        if (cancelled) return;
        setActiveRun(updatedRun);
        if (updatedRun.status !== lastRunStatusRef.current) {
          const prev = lastRunStatusRef.current;
          lastRunStatusRef.current = updatedRun.status;
          if (
            updatedRun.status === "completed" ||
            updatedRun.status === "failed" ||
            updatedRun.status === "awaiting_approval"
          ) {
            setRunningNodeId(null);
            void onRefreshProject();
            if (prev && updatedRun.status === "completed") {
              const notifNode = updatedRun.node_runs.find(
                (nr) => nr.node_type === "output" && nr.metadata_json?.output_kind === "notification"
              );
              if (notifNode) {
                const title = String(notifNode.metadata_json?.title || "Notificación de flujo");
                showToast(`🔔 ${title}: ${(notifNode.output_text || "").slice(0, 140)}`);
                if (
                  typeof window !== "undefined" &&
                  "Notification" in window &&
                  Notification.permission === "granted"
                ) {
                  new Notification(title, {
                    body: (notifNode.output_text || "").slice(0, 200),
                  });
                }
              } else {
                showToast("Flujo completado.");
              }
            }
          }
        }
      } catch {
        // Ignorar fallos transitorios de polling
      }
    };
    const timer = setInterval(() => void poll(), 1200);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeWorkflowId, activeRun, isRunActive, projectId, onRefreshProject, showToast]);

  // Resaltar aristas conectadas a nodos en ejecución
  useEffect(() => {
    const runningIds = new Set(
      (activeRun?.node_runs || []).filter((nr) => nr.status === "running").map((nr) => nr.node_id)
    );
    setEdges((eds) =>
      eds.map((e) => {
        const shouldAnimate = runningIds.has(e.target) || runningIds.has(e.source);
        if (Boolean(e.animated) === shouldAnimate) return e;
        return { ...e, animated: shouldAnimate };
      })
    );
  }, [activeRun, setEdges]);

  const selectWorkflow = useCallback((wfId: string) => {
    setActiveWorkflowId(wfId);
    setOpenTabIds((prev) => (prev.includes(wfId) ? prev : [...prev, wfId]));
    setShowGallery(false);
    setShowAllMenu(false);
  }, []);

  async function handleSelectTemplate(tpl: WorkflowTemplateItem) {
    setCreatingTemplateKey(tpl.key);
    onError(null);
    try {
      const created = await apiFetch<WorkflowItem>(`/api/v1/projects/${projectId}/workflows`, {
        method: "POST",
        body: JSON.stringify({
          template_key: tpl.key,
          name: tpl.key === "blank" ? `Flujo ${workflows.length + 1}` : tpl.name,
        }),
      });
      setWorkflows((prev) => [created, ...prev]);
      loadedWorkflowIdRef.current = null;
      selectWorkflow(created.id);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear el flujo");
    } finally {
      setCreatingTemplateKey(null);
    }
  }

  async function handleToggleEnabled() {
    if (!activeWorkflow) return;
    if (saveState !== "saved") {
      await persistGraphNow(activeWorkflow.id, latestNodesRef.current, latestEdgesRef.current);
    }
    try {
      const updated = await apiFetch<WorkflowItem>(
        `/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}`,
        {
          method: "PATCH",
          body: JSON.stringify({ is_enabled: !activeWorkflow.is_enabled }),
        }
      );
      setWorkflows((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo cambiar el estado del flujo");
    }
  }

  async function handleRenameWorkflow(wf: WorkflowItem) {
    const nextName = await prompt({
      title: "Renombrar flujo",
      defaultValue: wf.name,
      confirmLabel: "Guardar",
      placeholder: "Nombre del flujo",
    });
    if (!nextName?.trim()) return;
    try {
      const updated = await apiFetch<WorkflowItem>(
        `/api/v1/projects/${projectId}/workflows/${wf.id}`,
        {
          method: "PATCH",
          body: JSON.stringify({ name: nextName.trim() }),
        }
      );
      setWorkflows((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo renombrar el flujo");
    }
  }

  async function handleDuplicateWorkflow(wf: WorkflowItem) {
    try {
      const created = await apiFetch<WorkflowItem>(`/api/v1/projects/${projectId}/workflows`, {
        method: "POST",
        body: JSON.stringify({
          name: `${wf.name} (copia)`,
          description: wf.description,
          graph_json: wf.graph_json,
          is_enabled: false,
        }),
      });
      setWorkflows((prev) => [created, ...prev]);
      selectWorkflow(created.id);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo duplicar el flujo");
    }
  }

  async function handleDeleteWorkflow(wf: WorkflowItem) {
    const ok = await confirm({
      title: `¿Eliminar "${wf.name}"?`,
      message: "Se borrarán el diseño del lienzo y su historial de ejecuciones.",
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    try {
      await apiFetch<void>(`/api/v1/projects/${projectId}/workflows/${wf.id}`, {
        method: "DELETE",
      });
      const remaining = workflows.filter((w) => w.id !== wf.id);
      setWorkflows(remaining);
      setOpenTabIds((prev) => prev.filter((id) => id !== wf.id));
      if (activeWorkflowId === wf.id) {
        loadedWorkflowIdRef.current = null;
        if (remaining.length > 0) {
          setActiveWorkflowId(remaining[0].id);
        } else {
          setActiveWorkflowId(null);
          setShowGallery(true);
        }
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar el flujo");
    }
  }

  const triggerExecution = useCallback(
    async (mode: "manual" | "from_node" | "single_node", targetNodeId?: string) => {
      if (!activeWorkflow) return;
      onError(null);
      await persistGraphNow(activeWorkflow.id, latestNodesRef.current, latestEdgesRef.current);
      if (mode === "single_node" && targetNodeId) {
        setRunningNodeId(targetNodeId);
      }
      try {
        const run = await apiFetch<WorkflowRunItem>(
          `/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}/run`,
          {
            method: "POST",
            body: JSON.stringify({
              trigger_mode: mode,
              target_node_id: targetNodeId ?? null,
            }),
          }
        );
        setActiveRun(run);
        lastRunStatusRef.current = run.status;
      } catch (err) {
        setRunningNodeId(null);
        onError(err instanceof Error ? err.message : "No se pudo iniciar la ejecución");
      }
    },
    [activeWorkflow, projectId, persistGraphNow, onError]
  );

  async function handleCancelRun() {
    if (!activeWorkflow || !activeRun) return;
    try {
      const updated = await apiFetch<WorkflowRunItem>(
        `/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}/runs/${activeRun.id}/cancel`,
        { method: "POST" }
      );
      setActiveRun(updated);
      setRunningNodeId(null);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo cancelar la ejecución");
    }
  }

  const decideApprovalNode = useCallback(
    async (nodeId: string, approved: boolean) => {
      if (!activeWorkflow || !activeRun) return;
      try {
        const updated = await apiFetch<WorkflowRunItem>(
          `/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}/runs/${activeRun.id}/nodes/${nodeId}/decide`,
          {
            method: "POST",
            body: JSON.stringify({ approved }),
          }
        );
        setActiveRun(updated);
        lastRunStatusRef.current = updated.status;
        void onRefreshProject();
      } catch (err) {
        onError(err instanceof Error ? err.message : "No se pudo enviar la decisión");
      }
    },
    [activeWorkflow, activeRun, projectId, onRefreshProject, onError]
  );

  const loadHistory = async () => {
    if (!activeWorkflow) return;
    try {
      const list = await apiFetch<WorkflowRunItem[]>(
        `/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}/runs`
      );
      setRunsHistory(list);
      setShowHistory(true);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo cargar el historial");
    }
  };

  async function handleExportWorkflow(wf: WorkflowItem) {
    if (wf.id === activeWorkflow?.id && saveState !== "saved") {
      await persistGraphNow(wf.id, latestNodesRef.current, latestEdgesRef.current);
    }
    try {
      const payload = await apiFetch<Record<string, unknown>>(
        `/api/v1/projects/${projectId}/workflows/${wf.id}/export`
      );
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeName = wf.name
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, "-")
        .replace(/^-+|-+$/g, "");
      a.href = url;
      a.download = `${safeName || "flujo"}.workflow.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast(`Flujo "${wf.name}" exportado a JSON.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo exportar el flujo");
    }
  }

  async function handleImportWorkflowFile(ev: ChangeEvent<HTMLInputElement>) {
    const file = ev.target.files?.[0];
    ev.target.value = "";
    if (!file) return;
    onError(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as Record<string, unknown>;
      const created = await apiFetch<WorkflowItem>(
        `/api/v1/projects/${projectId}/workflows/import`,
        {
          method: "POST",
          body: JSON.stringify(parsed),
        }
      );
      setWorkflows((prev) => [created, ...prev]);
      loadedWorkflowIdRef.current = null;
      selectWorkflow(created.id);
      showToast(`Flujo "${created.name}" importado.`);
    } catch (err) {
      onError(
        err instanceof Error ? err.message : "El archivo JSON no tiene un formato de flujo válido"
      );
    }
  }

  const copyText = (key: string, text: string) => {
    if (!navigator.clipboard) return;
    void navigator.clipboard.writeText(text).then(() => {
      setCopiedBlock(key);
      setTimeout(() => setCopiedBlock((prev) => (prev === key ? null : prev)), 1800);
    });
  };

  const onRotateWebhookToken = useCallback(async () => {
    if (!activeWorkflow) return null;
    try {
      const res = await apiFetch<{
        workflow_id: string;
        webhook_enabled: boolean;
        webhook_url: string;
        token: string;
      }>(`/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}/webhook-token`, {
        method: "POST",
      });
      setWorkflows((prev) =>
        prev.map((w) =>
          w.id === activeWorkflow.id
            ? { ...w, webhook_enabled: true, has_webhook_token: true }
            : w
        )
      );
      showToast("Token de webhook generado y activado.");
      return { webhook_url: res.webhook_url, token: res.token };
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo generar el token de webhook");
      return null;
    }
  }, [activeWorkflow, projectId, onError, showToast]);

  const onDisableWebhook = useCallback(async () => {
    if (!activeWorkflow) return;
    try {
      const updated = await apiFetch<WorkflowItem>(
        `/api/v1/projects/${projectId}/workflows/${activeWorkflow.id}/webhook-token`,
        { method: "DELETE" }
      );
      setWorkflows((prev) => prev.map((w) => (w.id === updated.id ? updated : w)));
      showToast("Webhook desactivado.");
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo desactivar el webhook");
    }
  }, [activeWorkflow, projectId, onError, showToast]);

  const onConnect: OnConnect = useCallback(
    (connection: Connection) => {
      if (!connection.source || !connection.target || connection.source === connection.target) {
        return;
      }
      setEdges((eds) =>
        addEdge(
          {
            ...connection,
            id: `e-${connection.source}-${connection.sourceHandle || "out"}-${connection.target}-${Date.now()}`,
            type: "workflow",
            markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
          },
          eds
        )
      );
    },
    [setEdges]
  );

  const updateNodeData = useCallback(
    (nodeId: string, patch: Record<string, unknown>) => {
      setNodes((nds) =>
        nds.map((n) => (n.id === nodeId ? { ...n, data: { ...(n.data || {}), ...patch } } : n))
      );
    },
    [setNodes]
  );

  const deleteNode = useCallback(
    (nodeId: string) => {
      setNodes((nds) => nds.filter((n) => n.id !== nodeId));
      setEdges((eds) => eds.filter((e) => e.source !== nodeId && e.target !== nodeId));
    },
    [setNodes, setEdges]
  );

  const addNodeToCanvas = useCallback(
    (kind: WorkflowNodeKind) => {
      setShowAddMenu(false);
      const vp = reactFlow.getViewport();
      const offset = (latestNodesRef.current.length % 5) * 28;
      const centerX = Math.round((-vp.x + 420) / (vp.zoom || 1) + offset);
      const centerY = Math.round((-vp.y + 220) / (vp.zoom || 1) + offset);
      const newNode: Node = {
        id: `${kind}-${Date.now().toString(36)}`,
        type: kind,
        position: { x: centerX, y: centerY },
        data: makeDefaultNodeData(kind, agents, conversations),
        ...(kind === "note" ? { width: 250, height: 175, style: { width: 250, height: 175 } } : {}),
      };
      setNodes((nds) => [...nds, newNode]);
    },
    [reactFlow, agents, conversations, setNodes]
  );

  const handleAutoLayout = useCallback(() => {
    const functional = latestNodesRef.current.filter((n) => n.type !== "note");
    const notesOnly = latestNodesRef.current.filter((n) => n.type === "note");
    const indeg = new Map<string, number>();
    const adj = new Map<string, string[]>();
    for (const n of functional) {
      indeg.set(n.id, 0);
      adj.set(n.id, []);
    }
    for (const e of latestEdgesRef.current) {
      if (indeg.has(e.source) && indeg.has(e.target)) {
        adj.get(e.source)!.push(e.target);
        indeg.set(e.target, (indeg.get(e.target) || 0) + 1);
      }
    }
    const level = new Map<string, number>();
    const q: string[] = [];
    for (const [id, deg] of indeg.entries()) {
      if (deg === 0) {
        level.set(id, 0);
        q.push(id);
      }
    }
    while (q.length > 0) {
      const curr = q.shift()!;
      const lvl = level.get(curr) || 0;
      for (const nxt of adj.get(curr) || []) {
        level.set(nxt, Math.max(level.get(nxt) || 0, lvl + 1));
        indeg.set(nxt, (indeg.get(nxt) || 1) - 1);
        if (indeg.get(nxt) === 0) q.push(nxt);
      }
    }
    const byCol = new Map<number, Node[]>();
    for (const n of functional) {
      const col = level.get(n.id) ?? 0;
      const arr = byCol.get(col) || [];
      arr.push(n);
      byCol.set(col, arr);
    }
    const positioned = functional.map((n) => {
      const col = level.get(n.id) ?? 0;
      const rowList = byCol.get(col) || [n];
      const rowIdx = rowList.indexOf(n);
      return {
        ...n,
        position: { x: 70 + col * 380, y: 120 + rowIdx * 240 },
      };
    });
    setNodes([...positioned, ...notesOnly]);
    setTimeout(() => reactFlow.fitView({ padding: 0.28, maxZoom: 1.05, duration: 250 }), 30);
  }, [reactFlow, setNodes]);

  const getUpstreamNodes = useCallback((nodeId: string) => {
    const incoming = new Set(
      latestEdgesRef.current.filter((e) => e.target === nodeId).map((e) => e.source)
    );
    return latestNodesRef.current
      .filter((n) => incoming.has(n.id) && n.type !== "note")
      .map((n) => ({
        id: n.id,
        type: String(n.type || "node"),
        label: String((n.data as Record<string, unknown>)?.label || n.id),
      }));
  }, []);

  const nodeRunsById = useMemo(() => {
    const map: Record<string, WorkflowNodeRunItem> = {};
    for (const nr of activeRun?.node_runs || []) {
      map[nr.node_id] = nr;
    }
    return map;
  }, [activeRun]);

  const onInspectNode = useCallback((nodeId: string) => {
    setShowRawMeta(false);
    setInspectedNodeId((prev) => (prev === nodeId ? null : nodeId));
  }, []);

  const contextValue = useMemo(
    () => ({
      agents,
      conversations,
      providers,
      routines,
      instructionFiles,
      loadingInstructionFiles,
      modelsByProvider,
      nodeRunsById,
      activeWorkflowId: activeWorkflow?.id ?? null,
      activeWorkflowWebhookEnabled: Boolean(activeWorkflow?.webhook_enabled),
      activeWorkflowHasWebhookToken: Boolean(activeWorkflow?.has_webhook_token),
      activeWorkflowRunId: activeRun?.id ?? null,
      runningNodeId,
      inspectedNodeId,
      isExecutingRun: isRunActive,
      updateNodeData,
      deleteNode,
      runFromTrigger: (nid: string) => void triggerExecution("from_node", nid),
      runSingleNode: (nid: string) => void triggerExecution("single_node", nid),
      decideApprovalNode: (nid: string, approved: boolean) =>
        void decideApprovalNode(nid, approved),
      onRotateWebhookToken,
      onDisableWebhook,
      onInspectNode,
      fetchProviderModels: (pid: string) => void fetchProviderModels(pid),
      refreshInstructionFiles: () => void refreshInstructionFiles(),
      getUpstreamNodes,
    }),
    [
      agents,
      conversations,
      providers,
      routines,
      instructionFiles,
      loadingInstructionFiles,
      modelsByProvider,
      nodeRunsById,
      activeWorkflow?.id,
      activeWorkflow?.webhook_enabled,
      activeWorkflow?.has_webhook_token,
      activeRun?.id,
      runningNodeId,
      inspectedNodeId,
      isRunActive,
      updateNodeData,
      deleteNode,
      triggerExecution,
      decideApprovalNode,
      onRotateWebhookToken,
      onDisableWebhook,
      onInspectNode,
      fetchProviderModels,
      refreshInstructionFiles,
      getUpstreamNodes,
    ]
  );

  const openTabWorkflows = openTabIds
    .map((id) => workflows.find((w) => w.id === id))
    .filter((w): w is WorkflowItem => Boolean(w));

  const inspectedNode = inspectedNodeId
    ? nodes.find((n) => n.id === inspectedNodeId) ?? null
    : null;
  const inspectedNodeRun = inspectedNodeId ? nodeRunsById[inspectedNodeId] ?? null : null;
  const isViewingHistoricalRun = Boolean(
    activeRun && activeWorkflow?.latest_run && activeRun.id !== activeWorkflow.latest_run.id
  );

  return (
    <WorkflowCanvasContext.Provider value={contextValue}>
      <input
        ref={importInputRef}
        type="file"
        accept="application/json,.json"
        aria-label="Importar flujo desde archivo JSON"
        onChange={(e) => void handleImportWorkflowFile(e)}
        className="hidden"
      />
      <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-canvas text-foreground">
        {/* Barra superior de flujos estilo OpenBot */}
        <div className="h-11 shrink-0 border-b border-border-subtle bg-surface/90 px-3 flex items-center justify-between gap-2 z-20">
          <div className="flex items-center gap-1.5 min-w-0 overflow-x-auto scrollbar-thin">
            {/* Selector Todos los flujos */}
            <div ref={allMenuRef} className="relative shrink-0">
              <button
                type="button"
                onClick={() => setShowAllMenu((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border-subtle bg-elevated/90 px-2.5 py-1 text-xs font-medium text-foreground hover:border-border-strong transition-colors cursor-pointer"
              >
                <LayoutGrid className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
                <span>Todos los flujos</span>
                <span className="font-mono text-[11px] text-muted">{workflows.length}</span>
                <ChevronDown className="h-3 w-3 text-muted" aria-hidden="true" />
              </button>

              {showAllMenu && (
                <div
                  onMouseLeave={() => setShowAllMenu(false)}
                  className="fixed mt-1.5 z-50 w-72 rounded-2xl border border-border-strong bg-elevated p-1.5 shadow-2xl space-y-1"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setShowAllMenu(false);
                      setShowGallery(true);
                    }}
                    className="w-full flex items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-accent hover:bg-surface transition-colors cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Nuevo flujo desde plantilla...</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setShowAllMenu(false);
                      importInputRef.current?.click();
                    }}
                    className="w-full flex items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-secondary hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
                  >
                    <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Importar flujo (.json)...</span>
                  </button>
                  <div className="border-t border-border-subtle my-1" />
                  {workflows.length === 0 ? (
                    <p className="px-2.5 py-2 text-xs text-muted">Todavía no creaste flujos.</p>
                  ) : (
                    <div className="max-h-64 overflow-y-auto scrollbar-thin space-y-0.5">
                      {workflows.map((wf) => (
                        <div
                          key={wf.id}
                          className={`group flex items-center gap-1 rounded-xl px-2 py-1.5 text-xs ${
                            wf.id === activeWorkflowId && !showGallery
                              ? "bg-surface text-foreground font-medium"
                              : "text-secondary hover:bg-surface/70 hover:text-foreground"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => selectWorkflow(wf.id)}
                            className="flex-1 min-w-0 flex items-center gap-2 text-left cursor-pointer"
                          >
                            <span
                              className={`h-2 w-2 rounded-full shrink-0 ${
                                wf.is_enabled ? "bg-emerald-400" : "bg-zinc-500"
                              }`}
                            />
                            <span className="truncate">{wf.name}</span>
                          </button>
                          <button
                            type="button"
                            title="Renombrar"
                            onClick={() => void handleRenameWorkflow(wf)}
                            className="rounded p-1 text-muted hover:text-foreground opacity-0 group-hover:opacity-100 cursor-pointer"
                          >
                            <Pencil className="h-3 w-3" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            title="Exportar JSON"
                            onClick={() => {
                              setShowAllMenu(false);
                              void handleExportWorkflow(wf);
                            }}
                            className="rounded p-1 text-muted hover:text-foreground opacity-0 group-hover:opacity-100 cursor-pointer"
                          >
                            <Download className="h-3 w-3" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            title="Duplicar"
                            onClick={() => void handleDuplicateWorkflow(wf)}
                            className="rounded p-1 text-muted hover:text-foreground opacity-0 group-hover:opacity-100 cursor-pointer"
                          >
                            <Copy className="h-3 w-3" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            title="Eliminar"
                            onClick={() => void handleDeleteWorkflow(wf)}
                            className="rounded p-1 text-muted hover:text-danger opacity-0 group-hover:opacity-100 cursor-pointer"
                          >
                            <Trash2 className="h-3 w-3" aria-hidden="true" />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Pestañas abiertas */}
            {openTabWorkflows.map((wf) => {
              const isSelected = !showGallery && wf.id === activeWorkflowId;
              return (
                <div
                  key={wf.id}
                  className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs transition-colors shrink-0 ${
                    isSelected
                      ? "border-border-strong bg-elevated text-foreground font-medium"
                      : "border-transparent bg-transparent text-muted hover:text-foreground hover:bg-elevated/50"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => selectWorkflow(wf.id)}
                    className="max-w-[160px] truncate cursor-pointer"
                  >
                    {wf.name}
                  </button>
                  {openTabWorkflows.length > 1 && (
                    <button
                      type="button"
                      aria-label={`Cerrar pestaña ${wf.name}`}
                      onClick={() => {
                        setOpenTabIds((prev) => prev.filter((id) => id !== wf.id));
                        if (activeWorkflowId === wf.id) {
                          const nextId = openTabIds.find((id) => id !== wf.id) ?? null;
                          setActiveWorkflowId(nextId);
                        }
                      }}
                      className="rounded p-0.5 text-muted hover:text-foreground cursor-pointer"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                </div>
              );
            })}

            <button
              type="button"
              aria-label="Crear nuevo flujo"
              title="Nuevo flujo desde plantilla"
              onClick={() => setShowGallery(true)}
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          {activeWorkflow && !showGallery && (
            <div className="flex items-center gap-2 shrink-0">
              <span className="hidden md:inline-flex items-center gap-1 text-[11px] text-muted">
                {saveState === "saving" ? (
                  <>
                    <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                    <span>Guardando...</span>
                  </>
                ) : saveState === "dirty" ? (
                  <span>Sin guardar</span>
                ) : (
                  <>
                    <CheckCircle2 className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                    <span>Guardado</span>
                  </>
                )}
              </span>

              <button
                type="button"
                onClick={() => void handleToggleEnabled()}
                title="Activar o pausar la programación automática"
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer ${
                  activeWorkflow.is_enabled
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-400"
                    : "border-border-subtle bg-elevated text-secondary hover:text-foreground"
                }`}
              >
                {activeWorkflow.is_enabled ? (
                  <>
                    <Clock className="h-3 w-3" aria-hidden="true" />
                    <span>Activo</span>
                  </>
                ) : (
                  <>
                    <Pause className="h-3 w-3" aria-hidden="true" />
                    <span>En pausa</span>
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={() => void handleExportWorkflow(activeWorkflow)}
                title="Exportar flujo como JSON"
                aria-label="Exportar flujo como JSON"
                className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-elevated px-2.5 py-1 text-xs text-secondary hover:text-foreground hover:border-border-strong cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden xl:inline">Exportar</span>
              </button>

              <div ref={historyMenuRef} className="relative">
                <button
                  type="button"
                  onClick={() => (showHistory ? setShowHistory(false) : void loadHistory())}
                  title="Historial de ejecuciones"
                  className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-elevated px-2.5 py-1 text-xs text-secondary hover:text-foreground hover:border-border-strong cursor-pointer"
                >
                  <History className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">Historial</span>
                </button>
                {showHistory && (
                  <div className="fixed right-4 mt-1.5 z-50 w-80 rounded-2xl border border-border-strong bg-elevated p-3 shadow-2xl space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-foreground">
                        Últimas ejecuciones
                      </span>
                      <div className="flex items-center gap-1">
                        {isViewingHistoricalRun && activeWorkflow.latest_run && (
                          <button
                            type="button"
                            onClick={() => {
                              setActiveRun(activeWorkflow.latest_run);
                              setInspectedNodeId(null);
                              setShowHistory(false);
                            }}
                            className="rounded px-1.5 py-0.5 text-[10px] font-medium text-accent hover:bg-surface cursor-pointer"
                          >
                            Ir al último
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setShowHistory(false)}
                          className="rounded p-1 text-muted hover:text-foreground cursor-pointer"
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                    {runsHistory.length === 0 ? (
                      <p className="text-xs text-muted py-2">Sin ejecuciones registradas.</p>
                    ) : (
                      <div className="max-h-64 overflow-y-auto scrollbar-thin space-y-1">
                        {runsHistory.map((r) => {
                          const meta = RUN_STATUS_META[r.status] || {
                            label: r.status,
                            dot: "bg-zinc-400",
                          };
                          const isSelectedRun = activeRun?.id === r.id;
                          const runDur =
                            r.finished_at && r.started_at
                              ? formatDurationMs(
                                  new Date(r.finished_at).getTime() -
                                    new Date(r.started_at).getTime()
                                )
                              : "";
                          return (
                            <button
                              key={r.id}
                              type="button"
                              onClick={() => {
                                setActiveRun(r);
                                setInspectedNodeId(null);
                                setShowHistory(false);
                              }}
                              className={`w-full flex items-center justify-between gap-2 rounded-xl border px-2.5 py-2 text-left text-xs cursor-pointer ${
                                isSelectedRun
                                  ? "border-accent bg-accent/10"
                                  : "border-border-subtle bg-surface/80 hover:border-border-strong"
                              }`}
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                <span className={`h-2 w-2 rounded-full shrink-0 ${meta.dot}`} />
                                <div className="min-w-0">
                                  <div className="font-medium text-foreground truncate">
                                    {meta.label} · {r.trigger_mode}
                                  </div>
                                  <div className="text-[10px] text-muted">
                                    {new Date(r.started_at).toLocaleString()}
                                  </div>
                                </div>
                              </div>
                              <div className="text-right font-mono text-[10px] text-muted shrink-0">
                                <div>{r.node_runs.length} pasos</div>
                                {runDur && <div>{runDur}</div>}
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {isRunActive ? (
                <button
                  type="button"
                  onClick={() => void handleCancelRun()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-danger/50 bg-red-500/15 px-3 py-1 text-xs font-semibold text-red-400 hover:bg-red-500/25 transition-colors cursor-pointer"
                >
                  <Square className="h-3 w-3 fill-current" aria-hidden="true" />
                  <span>Detener</span>
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => void triggerExecution("manual")}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1 text-xs font-semibold text-canvas hover:opacity-90 transition-opacity cursor-pointer"
                >
                  <Play className="h-3 w-3 fill-current" aria-hidden="true" />
                  <span>Ejecutar flujo</span>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Contenido principal: Galería de plantillas o Lienzo */}
        {loading ? (
          <div className="flex-1 flex items-center justify-center text-xs text-muted gap-2">
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            <span>Cargando flujos de trabajo...</span>
          </div>
        ) : showGallery || !activeWorkflow ? (
          <WorkflowTemplatesGallery
            templates={templates}
            creatingKey={creatingTemplateKey}
            canCancel={workflows.length > 0 && Boolean(activeWorkflowId)}
            onSelectTemplate={(tpl) => void handleSelectTemplate(tpl)}
            onCancel={() => setShowGallery(false)}
          />
        ) : (
          <div className="relative flex-1 min-h-0 ade-workflow-canvas">
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={WORKFLOW_NODE_TYPES}
              edgeTypes={EDGE_TYPES}
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              onConnect={onConnect}
              panOnDrag={interactionTool === "pan" ? true : [1, 2]}
              selectionOnDrag={interactionTool === "select"}
              onMoveEnd={(_ev, vp) => setZoomPct(Math.round((vp.zoom || 1) * 100))}
              fitView
              fitViewOptions={{ padding: 0.28, maxZoom: 1.05 }}
              deleteKeyCode={["Backspace", "Delete"]}
              proOptions={{ hideAttribution: true }}
            >
              <Background
                variant={BackgroundVariant.Dots}
                gap={20}
                size={1.25}
                color="color-mix(in srgb, var(--text-muted) 28%, transparent)"
              />
              {showMinimap && (
                <MiniMap
                  pannable
                  zoomable
                  nodeColor={(n) => {
                    switch (n.type) {
                      case "trigger":
                        return "#f59e0b";
                      case "agent":
                        return "#10b981";
                      case "condition":
                        return "#8b5cf6";
                      case "approval":
                        return "#f97316";
                      case "output":
                        return "#3b82f6";
                      case "note":
                        return "#fcd34d";
                      default:
                        return "#94a3b8";
                    }
                  }}
                />
              )}
            </ReactFlow>

            {/* Banner de estado de ejecución o error */}
            {(activeRun || toastMsg) && (
              <div className="pointer-events-none absolute top-3 left-1/2 -translate-x-1/2 z-20 flex flex-col items-center gap-1.5">
                {activeRun && (
                  <div className="pointer-events-auto inline-flex items-center gap-2 rounded-full border border-border-strong bg-surface/95 px-3 py-1 text-[11px] shadow-lg">
                    <span
                      className={`h-2 w-2 rounded-full ${
                        (RUN_STATUS_META[activeRun.status] || { dot: "bg-zinc-400" }).dot
                      }`}
                    />
                    <span className="font-medium text-foreground">
                      {(RUN_STATUS_META[activeRun.status] || { label: activeRun.status }).label}
                    </span>
                    {isViewingHistoricalRun && (
                      <button
                        type="button"
                        onClick={() => {
                          setActiveRun(activeWorkflow.latest_run ?? null);
                          setInspectedNodeId(null);
                        }}
                        className="rounded-full bg-accent/15 px-2 py-0.5 text-[10px] font-medium text-accent hover:bg-accent/25 cursor-pointer"
                      >
                        Histórico · Volver al último
                      </button>
                    )}
                    {activeRun.error_message && (
                      <span className="max-w-xs truncate text-red-400">
                        · {activeRun.error_message}
                      </span>
                    )}
                  </div>
                )}
                {toastMsg && (
                  <div className="pointer-events-auto rounded-xl border border-accent/40 bg-elevated/95 px-3.5 py-2 text-xs font-medium text-foreground shadow-xl">
                    {toastMsg}
                  </div>
                )}
              </div>
            )}

            {/* Drawer lateral de inspección de nodo */}
            {inspectedNodeId && inspectedNodeRun && (
              <aside
                aria-label="Inspector de ejecución del nodo"
                className="absolute top-3 right-3 bottom-20 z-30 w-80 sm:w-96 flex flex-col rounded-2xl border border-border-strong bg-surface/95 shadow-2xl backdrop-blur-sm overflow-hidden"
              >
                <div className="flex items-center justify-between gap-2 border-b border-border-subtle px-3.5 py-2.5">
                  <div className="min-w-0">
                    <div className="text-xs font-semibold text-foreground truncate">
                      {String(
                        (inspectedNode?.data as Record<string, unknown> | undefined)?.label ||
                          inspectedNodeRun.node_id
                      )}
                    </div>
                    <div className="font-mono text-[10px] text-muted truncate">
                      {inspectedNodeRun.node_type} · {inspectedNodeRun.node_id}
                    </div>
                  </div>
                  <button
                    type="button"
                    aria-label="Cerrar inspector"
                    onClick={() => setInspectedNodeId(null)}
                    className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                </div>

                <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-3.5 space-y-3 text-xs">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded-full border border-border-subtle bg-elevated px-2 py-0.5 text-[10.5px] font-medium text-foreground">
                      {inspectedNodeRun.status}
                    </span>
                    {typeof inspectedNodeRun.metadata_json?.duration_ms === "number" && (
                      <span className="rounded-full border border-border-subtle bg-elevated px-2 py-0.5 font-mono text-[10.5px] text-secondary">
                        {formatDurationMs(inspectedNodeRun.metadata_json.duration_ms)}
                      </span>
                    )}
                    {typeof inspectedNodeRun.metadata_json?.attempts === "number" &&
                      inspectedNodeRun.metadata_json.attempts > 1 && (
                        <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10.5px] text-amber-300">
                          {inspectedNodeRun.metadata_json.attempts} intentos
                        </span>
                      )}
                    {typeof inspectedNodeRun.metadata_json?.model_id === "string" &&
                      inspectedNodeRun.metadata_json.model_id && (
                        <span className="rounded-full border border-border-subtle bg-elevated px-2 py-0.5 font-mono text-[10px] text-muted truncate max-w-full">
                          {inspectedNodeRun.metadata_json.model_id}
                        </span>
                      )}
                  </div>

                  {(typeof inspectedNodeRun.metadata_json?.input_tokens === "number" ||
                    typeof inspectedNodeRun.metadata_json?.output_tokens === "number") && (
                    <div className="grid grid-cols-2 gap-2 rounded-xl border border-border-subtle bg-elevated/60 px-2.5 py-2 font-mono text-[10.5px] text-secondary">
                      <div>
                        In:{" "}
                        {Number(inspectedNodeRun.metadata_json?.input_tokens || 0).toLocaleString()}
                      </div>
                      <div>
                        Out:{" "}
                        {Number(
                          inspectedNodeRun.metadata_json?.output_tokens || 0
                        ).toLocaleString()}
                      </div>
                    </div>
                  )}

                  {inspectedNodeRun.error_message && (
                    <div className="rounded-xl border border-red-500/40 bg-red-500/10 p-2.5 space-y-1">
                      <div className="flex items-center justify-between text-[10.5px] font-semibold text-red-400">
                        <span>Error</span>
                        <button
                          type="button"
                          onClick={() =>
                            copyText("err", inspectedNodeRun.error_message || "")
                          }
                          className="inline-flex items-center gap-1 text-[10px] hover:underline cursor-pointer"
                        >
                          {copiedBlock === "err" ? (
                            <Check className="h-3 w-3" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                          <span>{copiedBlock === "err" ? "Copiado" : "Copiar"}</span>
                        </button>
                      </div>
                      <pre className="whitespace-pre-wrap break-words font-mono text-[11px] text-red-200 max-h-36 overflow-y-auto scrollbar-thin">
                        {inspectedNodeRun.error_message}
                      </pre>
                    </div>
                  )}

                  {Array.isArray(inspectedNodeRun.metadata_json?.attempts_log) &&
                    inspectedNodeRun.metadata_json.attempts_log.length > 0 && (
                      <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-2.5 space-y-1">
                        <div className="text-[10.5px] font-semibold text-amber-300">
                          Reintentos previos
                        </div>
                        <div className="space-y-1 text-[11px] text-secondary">
                          {(
                            inspectedNodeRun.metadata_json.attempts_log as Array<{
                              attempt?: number;
                              error?: string;
                            }>
                          ).map((item, idx) => (
                            <div key={idx} className="font-mono text-[10.5px]">
                              #{item.attempt}: {item.error}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                  {inspectedNodeRun.input_text !== null &&
                    inspectedNodeRun.input_text !== "" && (
                      <div className="rounded-xl border border-border-subtle bg-elevated/50 p-2.5 space-y-1">
                        <div className="flex items-center justify-between text-[10.5px] font-semibold text-secondary">
                          <span>Entrada</span>
                          <button
                            type="button"
                            onClick={() =>
                              copyText("input", inspectedNodeRun.input_text || "")
                            }
                            className="inline-flex items-center gap-1 text-[10px] text-muted hover:text-foreground cursor-pointer"
                          >
                            {copiedBlock === "input" ? (
                              <Check className="h-3 w-3" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                            <span>{copiedBlock === "input" ? "Copiado" : "Copiar"}</span>
                          </button>
                        </div>
                        <pre className="whitespace-pre-wrap break-words text-[11px] text-foreground max-h-40 overflow-y-auto scrollbar-thin">
                          {inspectedNodeRun.input_text}
                        </pre>
                      </div>
                    )}

                  {typeof inspectedNodeRun.metadata_json?.resolved_prompt === "string" &&
                    inspectedNodeRun.metadata_json.resolved_prompt && (
                      <div className="rounded-xl border border-border-subtle bg-elevated/50 p-2.5 space-y-1">
                        <div className="flex items-center justify-between text-[10.5px] font-semibold text-secondary">
                          <span>Prompt resuelto</span>
                          <button
                            type="button"
                            onClick={() =>
                              copyText(
                                "prompt",
                                String(inspectedNodeRun.metadata_json.resolved_prompt || "")
                              )
                            }
                            className="inline-flex items-center gap-1 text-[10px] text-muted hover:text-foreground cursor-pointer"
                          >
                            {copiedBlock === "prompt" ? (
                              <Check className="h-3 w-3" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                            <span>{copiedBlock === "prompt" ? "Copiado" : "Copiar"}</span>
                          </button>
                        </div>
                        <pre className="whitespace-pre-wrap break-words text-[11px] text-foreground max-h-40 overflow-y-auto scrollbar-thin">
                          {inspectedNodeRun.metadata_json.resolved_prompt}
                        </pre>
                      </div>
                    )}

                  {inspectedNodeRun.output_text !== null &&
                    inspectedNodeRun.output_text !== "" && (
                      <div className="rounded-xl border border-border-subtle bg-elevated/50 p-2.5 space-y-1">
                        <div className="flex items-center justify-between text-[10.5px] font-semibold text-secondary">
                          <span>Salida</span>
                          <button
                            type="button"
                            onClick={() =>
                              copyText("output", inspectedNodeRun.output_text || "")
                            }
                            className="inline-flex items-center gap-1 text-[10px] text-muted hover:text-foreground cursor-pointer"
                          >
                            {copiedBlock === "output" ? (
                              <Check className="h-3 w-3" />
                            ) : (
                              <Copy className="h-3 w-3" />
                            )}
                            <span>{copiedBlock === "output" ? "Copiado" : "Copiar"}</span>
                          </button>
                        </div>
                        <pre className="whitespace-pre-wrap break-words text-[11px] text-foreground max-h-56 overflow-y-auto scrollbar-thin">
                          {inspectedNodeRun.output_text}
                        </pre>
                      </div>
                    )}

                  <div className="rounded-xl border border-border-subtle bg-elevated/30 p-2.5">
                    <button
                      type="button"
                      onClick={() => setShowRawMeta((v) => !v)}
                      className="w-full flex items-center justify-between text-[10.5px] font-semibold text-muted hover:text-foreground cursor-pointer"
                    >
                      <span>Metadata JSON</span>
                      <ChevronDown
                        className={`h-3.5 w-3.5 transition-transform ${
                          showRawMeta ? "rotate-180" : ""
                        }`}
                      />
                    </button>
                    {showRawMeta && (
                      <pre className="mt-2 whitespace-pre-wrap break-words font-mono text-[10px] text-secondary max-h-48 overflow-y-auto scrollbar-thin">
                        {JSON.stringify(inspectedNodeRun.metadata_json || {}, null, 2)}
                      </pre>
                    )}
                  </div>
                </div>
              </aside>
            )}

            {/* Controles abajo a la izquierda */}
            <div className="absolute bottom-4 left-4 z-20 flex items-center gap-0.5 rounded-xl border border-border-strong bg-surface/95 p-1 shadow-xl">
              <button
                type="button"
                aria-label="Alejar"
                onClick={() => void reactFlow.zoomOut({ duration: 150 })}
                className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
              >
                <Minus className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <span className="px-1.5 font-mono text-[11px] text-secondary min-w-[44px] text-center">
                {zoomPct}%
              </span>
              <button
                type="button"
                aria-label="Acercar"
                onClick={() => void reactFlow.zoomIn({ duration: 150 })}
                className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <div className="h-4 w-px bg-border-subtle mx-0.5" />
              <button
                type="button"
                title="Encuadrar flujo"
                aria-label="Encuadrar flujo"
                onClick={() =>
                  void reactFlow.fitView({ padding: 0.28, maxZoom: 1.05, duration: 220 })
                }
                className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
              >
                <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                title="Ordenar nodos automáticamente"
                aria-label="Ordenar nodos automáticamente"
                onClick={handleAutoLayout}
                className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
              >
                <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                title={showMinimap ? "Ocultar minimapa" : "Mostrar minimapa"}
                aria-label="Alternar minimapa"
                aria-pressed={showMinimap}
                onClick={() => setShowMinimap((v) => !v)}
                className={`rounded-lg p-1.5 transition-colors cursor-pointer ${
                  showMinimap
                    ? "bg-elevated text-foreground"
                    : "text-muted hover:text-foreground hover:bg-elevated"
                }`}
              >
                <MapIcon className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            {/* Dock flotante inferior centrado */}
            <div className="absolute bottom-4 left-1/2 -translate-x-1/2 z-20 flex items-center gap-1 rounded-2xl border border-border-strong bg-surface/95 p-1.5 shadow-2xl">
              <button
                type="button"
                title="Herramienta de selección"
                aria-label="Seleccionar"
                aria-pressed={interactionTool === "select"}
                onClick={() => setInteractionTool("select")}
                className={`rounded-xl p-2 transition-colors cursor-pointer ${
                  interactionTool === "select"
                    ? "bg-elevated text-foreground"
                    : "text-muted hover:text-foreground hover:bg-elevated/60"
                }`}
              >
                <MousePointer2 className="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                title="Mover lienzo (mano)"
                aria-label="Mover lienzo"
                aria-pressed={interactionTool === "pan"}
                onClick={() => setInteractionTool("pan")}
                className={`rounded-xl p-2 transition-colors cursor-pointer ${
                  interactionTool === "pan"
                    ? "bg-elevated text-foreground"
                    : "text-muted hover:text-foreground hover:bg-elevated/60"
                }`}
              >
                <Hand className="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                title="Agregar nota adhesiva libre"
                aria-label="Agregar nota adhesiva"
                onClick={() => addNodeToCanvas("note")}
                className="rounded-xl p-2 text-amber-400 hover:bg-elevated transition-colors cursor-pointer"
              >
                <StickyNote className="h-4 w-4" aria-hidden="true" />
              </button>

              <div className="h-5 w-px bg-border-subtle mx-1" />

              <div ref={addMenuRef} className="relative">
                <button
                  type="button"
                  onClick={() => setShowAddMenu((v) => !v)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-foreground px-3.5 py-2 text-xs font-semibold text-canvas hover:opacity-90 transition-opacity cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Añadir nodo</span>
                </button>

                {showAddMenu && (
                  <div className="absolute bottom-full right-0 mb-2 z-50 w-60 rounded-2xl border border-border-strong bg-elevated p-1.5 shadow-2xl space-y-0.5">
                    {[
                      {
                        kind: "trigger" as WorkflowNodeKind,
                        title: "Activador",
                        desc: "Programación, manual o texto",
                        icon: Zap,
                        tone: "text-amber-400",
                      },
                      {
                        kind: "agent" as WorkflowNodeKind,
                        title: "Agente",
                        desc: "Bot del proyecto con prompt y modelo",
                        icon: Bot,
                        tone: "text-emerald-400",
                      },
                      {
                        kind: "condition" as WorkflowNodeKind,
                        title: "Condición",
                        desc: "Bifurcación Sí / No según el texto",
                        icon: GitBranch,
                        tone: "text-violet-400",
                      },
                      {
                        kind: "approval" as WorkflowNodeKind,
                        title: "Aprobación humana",
                        desc: "Pausa el flujo hasta tu OK",
                        icon: ShieldCheck,
                        tone: "text-orange-400",
                      },
                      {
                        kind: "output" as WorkflowNodeKind,
                        title: "Salida",
                        desc: "Notificación, Chat, Archivo o Board",
                        icon: Send,
                        tone: "text-sky-400",
                      },
                      {
                        kind: "note" as WorkflowNodeKind,
                        title: "Nota adhesiva",
                        desc: "Anotación libre sobre el lienzo",
                        icon: StickyNote,
                        tone: "text-amber-300",
                      },
                    ].map((item) => {
                      const Icon = item.icon;
                      return (
                        <button
                          key={item.kind}
                          type="button"
                          onClick={() => addNodeToCanvas(item.kind)}
                          className="w-full flex items-start gap-2.5 rounded-xl px-2.5 py-2 text-left hover:bg-surface transition-colors cursor-pointer"
                        >
                          <Icon className={`h-4 w-4 mt-0.5 shrink-0 ${item.tone}`} aria-hidden="true" />
                          <div className="min-w-0">
                            <div className="text-xs font-semibold text-foreground">{item.title}</div>
                            <div className="text-[10px] text-muted leading-snug">{item.desc}</div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </WorkflowCanvasContext.Provider>
  );
}
