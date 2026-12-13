"use client";

import {
  ArrowLeft,
  Bell,
  Brain,
  Code2,
  Cpu,
  GitBranch,
  Import,
  Info,
  Menu,
  PanelLeftOpen,
  PanelRight,
  PanelRightClose,
  Pencil,
  Plus,
  SlidersHorizontal,
  StopCircle,
  Trash2,
  UserPlus,
  Users,
} from "lucide-react";
import { FormEvent, KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ActiveInboxDrawer } from "@/components/ActiveInboxDrawer";
import { BotAvatar } from "@/components/BotAvatar";
import { GlobalSearchModal } from "@/components/GlobalSearchModal";
import { QuickCommandsModal } from "@/components/QuickCommandsModal";
import { TabInfoModal, WorkspaceTabId } from "@/components/TabInfoModal";
import { useDialog } from "@/components/ThemedDialog";
import { ThemeToggle } from "@/components/ThemeToggle";
import { CreateBotModal } from "@/components/workspace/CreateBotModal";
import { CreateConversationModal } from "@/components/workspace/CreateConversationModal";
import { EditBotAppearanceModal } from "@/components/workspace/EditBotAppearanceModal";
import { EditorialChatThread } from "@/components/workspace/EditorialChatThread";
import { OnboardingWizardModal } from "@/components/workspace/OnboardingWizardModal";
import {
  InspectorTabId,
  RIGHT_PANEL_DEFAULT_WIDTH,
  RIGHT_PANEL_MAX_WIDTH,
  RIGHT_PANEL_MIN_WIDTH,
  RightInspectorPanel,
} from "@/components/workspace/RightInspectorPanel";
import { UnifiedChatComposer } from "@/components/workspace/UnifiedChatComposer";
import {
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
  WorkspaceSidebar,
} from "@/components/workspace/WorkspaceSidebar";
import { CoderWorkspaceView } from "@/features/coder/CoderWorkspaceView";
import { SettingsPanel } from "@/features/settings/SettingsPanel";
import { WorkflowsStudio } from "@/features/workflows/WorkflowsStudio";
import { getAgentColor } from "@/lib/agentColors";
import {
  ActiveInboxData,
  ActivityRunSummary,
  AgentMemoryItem,
  AgentPresetItem,
  AgentProfile,
  API_URL,
  apiFetch,
  apiUploadFile,
  ApprovalItem,
  BoardNoteItem,
  ChatMessage,
  Conversation,
  ConversationCompactResult,
  ConversationContextStatus,
  ConversationMemoryItem,
  GlobalSearchResult,
  MessageAttachment,
  OnboardingBootstrapResult,
  OnboardingStatus,
  PostMessageResult,
  Project,
  ProjectMetrics,
  ProviderItem,
  TaskItem,
} from "@/lib/api";
import { parseMentionSegments } from "@/lib/mentions";
import {
  expandQuickCommand,
  loadQuickCommands,
  QuickCommand,
} from "@/lib/quickCommands";

const inputBase =
  "rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

const STORAGE_RIGHT_OPEN = "ade:workspace:rightOpen";
const STORAGE_RIGHT_WIDTH = "ade:workspace:rightWidth";
const STORAGE_RIGHT_TAB = "ade:workspace:rightTab";
const STORAGE_SIDEBAR_COLLAPSED = "ade:workspace:sidebarCollapsed";
const STORAGE_SIDEBAR_WIDTH = "ade:workspace:sidebarWidth";

const VALID_INSPECTOR_TABS: ReadonlySet<string> = new Set([
  "pending",
  "board",
  "memory",
  "activity",
  "files",
  "routines",
  "voice",
]);

export default function WorkspacePage() {
  const [mainView, setMainView] = useState<"chat" | "coder" | "workflows" | "settings">("chat");
  const coderSseListenersRef = useRef<
    Set<(ev: { type: string; payload: Record<string, unknown> }) => void>
  >(new Set());
  const subscribeCoderSse = useCallback(
    (listener: (ev: { type: string; payload: Record<string, unknown> }) => void) => {
      coderSseListenersRef.current.add(listener);
      return () => {
        coderSseListenersRef.current.delete(listener);
      };
    },
    []
  );
  const [rightTab, setRightTab] = useState<InspectorTabId>("pending");
  const [rightPanelOpen, setRightPanelOpen] = useState(false);
  const [rightPanelWidth, setRightPanelWidth] = useState(RIGHT_PANEL_DEFAULT_WIDTH);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [sidebarWidth, setSidebarWidth] = useState(SIDEBAR_DEFAULT_WIDTH);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [layoutHydrated, setLayoutHydrated] = useState(false);

  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [agents, setAgents] = useState<AgentProfile[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConv, setActiveConv] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [notes, setNotes] = useState<BoardNoteItem[]>([]);
  const [pendingMemory, setPendingMemory] = useState<AgentMemoryItem[]>([]);
  const [activity, setActivity] = useState<ActivityRunSummary[]>([]);
  const [metrics, setMetrics] = useState<ProjectMetrics | null>(null);

  const [draftMsg, setDraftMsg] = useState("");
  const [pendingAttachments, setPendingAttachments] = useState<MessageAttachment[]>([]);
  const [uploadingAttachment, setUploadingAttachment] = useState(false);
  const [contextStatus, setContextStatus] = useState<ConversationContextStatus | null>(null);
  const [compactingContext, setCompactingContext] = useState(false);
  const [routingHint, setRoutingHint] = useState<string | null>(null);
  const [agentPresets, setAgentPresets] = useState<AgentPresetItem[]>([]);
  const [providers, setProviders] = useState<ProviderItem[]>([]);

  const [showCreateBotModal, setShowCreateBotModal] = useState(false);
  const [createConvModalMode, setCreateConvModalMode] = useState<"group" | "direct" | null>(null);
  const [openingBotId, setOpeningBotId] = useState<string | null>(null);

  const [updatingAgentChatSettings, setUpdatingAgentChatSettings] = useState(false);
  const [stoppingChain, setStoppingChain] = useState(false);

  const [replyToMsg, setReplyToMsg] = useState<ChatMessage | null>(null);
  const [expandedStepRunIds, setExpandedStepRunIds] = useState<Record<string, boolean>>({});
  const [showRoomMemories, setShowRoomMemories] = useState(false);
  const [roomMemories, setRoomMemories] = useState<ConversationMemoryItem[]>([]);
  const [newRoomMemory, setNewRoomMemory] = useState("");
  const [savingRoomMemory, setSavingRoomMemory] = useState(false);
  const [showRoomInstructions, setShowRoomInstructions] = useState(false);
  const [draftRoomInstructions, setDraftRoomInstructions] = useState("");
  const [savingRoomInstructions, setSavingRoomInstructions] = useState(false);
  const [showImportContext, setShowImportContext] = useState(false);
  const [importSourceConvId, setImportSourceConvId] = useState("");
  const [importingContext, setImportingContext] = useState(false);

  const [showGlobalSearch, setShowGlobalSearch] = useState(false);
  const [showActiveInbox, setShowActiveInbox] = useState(false);
  const [onboardingStatus, setOnboardingStatus] = useState<OnboardingStatus | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [activeInbox, setActiveInbox] = useState<ActiveInboxData | null>(null);
  const [webNotificationsEnabled, setWebNotificationsEnabled] = useState(false);

  const [showAddParticipants, setShowAddParticipants] = useState(false);
  const [showQuickModels, setShowQuickModels] = useState(false);
  const [addParticipantIds, setAddParticipantIds] = useState<string[]>([]);
  const [addingParticipants, setAddingParticipants] = useState(false);
  const [collapsedMsgIds, setCollapsedMsgIds] = useState<Record<string, boolean>>({});

  const [quickCommands, setQuickCommands] = useState<QuickCommand[]>([]);
  const [showQuickCommandsModal, setShowQuickCommandsModal] = useState(false);
  const [slashSelectedIdx, setSlashSelectedIdx] = useState(0);

  const [taskResponses, setTaskResponses] = useState<Record<string, string>>({});
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [noteKind, setNoteKind] = useState<"finding" | "decision" | "blocker" | "progress">(
    "finding"
  );
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [noteFilter, setNoteFilter] = useState<string>("all");

  const [error, setError] = useState<string | null>(null);
  const [infoTabId, setInfoTabId] = useState<WorkspaceTabId | null>(null);
  const { confirm, prompt } = useDialog();
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const chatInputRef = useRef<HTMLInputElement | null>(null);
  const chatHighlightRef = useRef<HTMLDivElement | null>(null);

  // Hidratar preferencias visuales desde localStorage sin desincronizar SSR
  useEffect(() => {
    try {
      const savedRightOpen = localStorage.getItem(STORAGE_RIGHT_OPEN);
      if (savedRightOpen !== null) {
        setRightPanelOpen(savedRightOpen === "true");
      } else if (typeof window !== "undefined") {
        setRightPanelOpen(window.innerWidth >= 1280);
      }
      const savedWidth = localStorage.getItem(STORAGE_RIGHT_WIDTH);
      if (savedWidth !== null) {
        const parsed = Number(savedWidth);
        if (!Number.isNaN(parsed)) {
          setRightPanelWidth(
            Math.min(RIGHT_PANEL_MAX_WIDTH, Math.max(RIGHT_PANEL_MIN_WIDTH, parsed))
          );
        }
      }
      const savedTab = localStorage.getItem(STORAGE_RIGHT_TAB);
      if (savedTab && VALID_INSPECTOR_TABS.has(savedTab)) {
        setRightTab(savedTab as InspectorTabId);
      }
      const savedSidebar = localStorage.getItem(STORAGE_SIDEBAR_COLLAPSED);
      if (savedSidebar !== null) {
        setSidebarCollapsed(savedSidebar === "true");
      }
      const savedSidebarWidth = localStorage.getItem(STORAGE_SIDEBAR_WIDTH);
      if (savedSidebarWidth !== null) {
        const parsed = Number(savedSidebarWidth);
        if (!Number.isNaN(parsed)) {
          setSidebarWidth(
            Math.min(SIDEBAR_MAX_WIDTH, Math.max(SIDEBAR_MIN_WIDTH, parsed))
          );
        }
      }
    } catch {
      // Ignorar si storage está bloqueado
    } finally {
      setLayoutHydrated(true);
    }
  }, []);

  useEffect(() => {
    if (!layoutHydrated) return;
    try {
      localStorage.setItem(STORAGE_RIGHT_OPEN, String(rightPanelOpen));
      localStorage.setItem(STORAGE_RIGHT_WIDTH, String(rightPanelWidth));
      localStorage.setItem(STORAGE_RIGHT_TAB, rightTab);
      localStorage.setItem(STORAGE_SIDEBAR_COLLAPSED, String(sidebarCollapsed));
      localStorage.setItem(STORAGE_SIDEBAR_WIDTH, String(sidebarWidth));
    } catch {
      // Ignorar errores de cuota
    }
  }, [
    layoutHydrated,
    rightPanelOpen,
    rightPanelWidth,
    rightTab,
    sidebarCollapsed,
    sidebarWidth,
  ]);

  useEffect(() => {
    if (mainView !== "chat") return;
    messagesEndRef.current?.scrollIntoView({ behavior: "auto" });
  }, [mainView, messages.length, activeConv?.id]);

  const agentsById = useMemo(
    () => Object.fromEntries(agents.map((a) => [a.id, a])),
    [agents]
  );
  const humanInputTasks = tasks.filter(
    (t) => t.requires_human && t.status === "awaiting_input"
  );
  const pendingHumanCount = approvals.length + humanInputTasks.length;

  const loadProjects = useCallback(async () => {
    try {
      const list = await apiFetch<Project[]>("/api/v1/projects");
      setProjects(list);
      if (list.length > 0 && !activeProject) {
        setActiveProject(list[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Iniciá sesión para acceder");
    }
  }, [activeProject]);

  const loadProjectData = useCallback(async (projectId: string) => {
    try {
      const [
        agentList,
        convList,
        apprList,
        taskList,
        noteList,
        actList,
        met,
        provList,
        pendingMemList,
        presetList,
      ] = await Promise.all([
        apiFetch<AgentProfile[]>(`/api/v1/projects/${projectId}/agents`),
        apiFetch<Conversation[]>(`/api/v1/projects/${projectId}/conversations`),
        apiFetch<ApprovalItem[]>(`/api/v1/projects/${projectId}/approvals?status=pending`),
        apiFetch<TaskItem[]>(`/api/v1/projects/${projectId}/tasks`),
        apiFetch<BoardNoteItem[]>(`/api/v1/projects/${projectId}/board/notes`),
        apiFetch<ActivityRunSummary[]>(`/api/v1/projects/${projectId}/activity`),
        apiFetch<ProjectMetrics>(`/api/v1/projects/${projectId}/metrics`),
        apiFetch<ProviderItem[]>(`/api/v1/projects/${projectId}/providers`),
        apiFetch<AgentMemoryItem[]>(`/api/v1/projects/${projectId}/agents/memory/pending`),
        apiFetch<AgentPresetItem[]>(`/api/v1/projects/${projectId}/agents/presets`).catch(
          () => []
        ),
      ]);
      setAgents(agentList);
      setConversations(convList);
      setApprovals(apprList);
      setTasks(taskList);
      setNotes(noteList);
      setPendingMemory(pendingMemList);
      setActivity(actList);
      setMetrics(met);
      setProviders(provList);
      setAgentPresets(presetList);
      if (convList.length > 0) {
        setActiveConv((prev) => {
          if (!prev) return convList[0];
          return convList.find((c) => c.id === prev.id) ?? convList[0];
        });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error al cargar el proyecto");
    }
  }, []);

  const loadMessages = useCallback(async (projectId: string, convId: string) => {
    try {
      const list = await apiFetch<ChatMessage[]>(
        `/api/v1/projects/${projectId}/conversations/${convId}/messages`
      );
      setMessages(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error al cargar mensajes");
    }
  }, []);

  const loadRoomMemories = useCallback(async (projectId: string, convId: string) => {
    try {
      const list = await apiFetch<ConversationMemoryItem[]>(
        `/api/v1/projects/${projectId}/conversations/${convId}/memories`
      );
      setRoomMemories(list);
    } catch {
      setRoomMemories([]);
    }
  }, []);

  const loadContextStatus = useCallback(async (projectId: string, convId: string) => {
    try {
      const st = await apiFetch<ConversationContextStatus>(
        `/api/v1/projects/${projectId}/conversations/${convId}/context-status`
      );
      setContextStatus(st);
    } catch {
      setContextStatus(null);
    }
  }, []);

  useEffect(() => {
    if (!activeProject || !activeConv) {
      setContextStatus(null);
      return;
    }
    void loadContextStatus(activeProject.id, activeConv.id);
  }, [activeProject, activeConv, messages.length, loadContextStatus]);

  async function handleCompactContext() {
    if (!activeProject || !activeConv) return;
    setCompactingContext(true);
    setError(null);
    try {
      await apiFetch<ConversationCompactResult>(
        `/api/v1/projects/${activeProject.id}/conversations/${activeConv.id}/compact`,
        { method: "POST" }
      );
      await loadProjectData(activeProject.id);
      await loadContextStatus(activeProject.id, activeConv.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo compactar el contexto");
    } finally {
      setCompactingContext(false);
    }
  }

  const refreshAgentsAndActivity = useCallback(async (projectId: string) => {
    try {
      const [agentList, actList, met] = await Promise.all([
        apiFetch<AgentProfile[]>(`/api/v1/projects/${projectId}/agents`),
        apiFetch<ActivityRunSummary[]>(`/api/v1/projects/${projectId}/activity`),
        apiFetch<ProjectMetrics>(`/api/v1/projects/${projectId}/metrics`),
      ]);
      setAgents(agentList);
      setActivity(actList);
      setMetrics(met);
    } catch {
      // Silencioso en refresco incremental SSE
    }
  }, []);

  const refreshApprovalsAndTasks = useCallback(async (projectId: string) => {
    try {
      const [apprList, taskList] = await Promise.all([
        apiFetch<ApprovalItem[]>(`/api/v1/projects/${projectId}/approvals?status=pending`),
        apiFetch<TaskItem[]>(`/api/v1/projects/${projectId}/tasks`),
      ]);
      setApprovals(apprList);
      setTasks(taskList);
    } catch {
      // Silencioso en refresco incremental SSE
    }
  }, []);

  const refreshConversations = useCallback(async (projectId: string) => {
    try {
      const convList = await apiFetch<Conversation[]>(
        `/api/v1/projects/${projectId}/conversations`
      );
      setConversations(convList);
      setActiveConv((prev) => {
        if (!prev) return convList[0] ?? null;
        return convList.find((c) => c.id === prev.id) ?? convList[0] ?? null;
      });
    } catch {
      // Silencioso en refresco incremental SSE
    }
  }, []);

  const refreshPendingMemory = useCallback(async (projectId: string) => {
    try {
      const list = await apiFetch<AgentMemoryItem[]>(
        `/api/v1/projects/${projectId}/agents/memory/pending`
      );
      setPendingMemory(list);
    } catch {
      // Silencioso en refresco incremental SSE
    }
  }, []);

  const activeConvIdRef = useRef<string | null>(null);
  const deltaSeqRef = useRef<Map<string, number>>(new Map());
  useEffect(() => {
    activeConvIdRef.current = activeConv?.id ?? null;
  }, [activeConv]);

  const loadActiveInbox = useCallback(async () => {
    try {
      const data = await apiFetch<ActiveInboxData>("/api/v1/inbox");
      setActiveInbox(data);
    } catch {
      // Silencioso
    }
  }, []);

  const seenNotifEventIdsRef = useRef<Set<string>>(new Set());
  const lastNotifByKindRef = useRef<Record<string, number>>({});

  const triggerWebNotification = useCallback(
    (
      title: string,
      body: string,
      opts?: { kind?: string; eventData?: string }
    ) => {
      if (typeof window === "undefined") return;

      if (opts?.eventData) {
        try {
          const parsed = JSON.parse(opts.eventData) as {
            id?: string;
            created_at?: string;
          };
          if (parsed.id) {
            if (seenNotifEventIdsRef.current.has(parsed.id)) return;
            seenNotifEventIdsRef.current.add(parsed.id);
            if (seenNotifEventIdsRef.current.size > 500) {
              const first = seenNotifEventIdsRef.current.values().next().value;
              if (first) seenNotifEventIdsRef.current.delete(first);
            }
          }
          if (parsed.created_at) {
            const ageMs = Date.now() - Date.parse(parsed.created_at);
            // Ignorar replay histórico al conectar/reconectar el stream SSE
            if (Number.isFinite(ageMs) && ageMs > 60_000) return;
          }
        } catch {
          // Si no es JSON válido, continuar con el cooldown por tipo
        }
      }

      if (opts?.kind) {
        const now = Date.now();
        const prev = lastNotifByKindRef.current[opts.kind] ?? 0;
        if (now - prev < 4000) return;
        lastNotifByKindRef.current[opts.kind] = now;
      }

      const tauri = (
        window as unknown as {
          __TAURI_INTERNALS__?: {
            invoke?: (cmd: string, args: Record<string, unknown>) => Promise<unknown>;
          };
        }
      ).__TAURI_INTERNALS__;
      if (tauri?.invoke) {
        void tauri.invoke("send_native_notification", { title, body }).catch(() => {});
        return;
      }
      if (
        !webNotificationsEnabled ||
        !("Notification" in window) ||
        Notification.permission !== "granted"
      ) {
        return;
      }
      try {
        const n = new Notification(title, { body });
        n.onclick = () => {
          window.focus();
          setShowActiveInbox(true);
        };
      } catch {
        // Ignorar si el navegador bloquea notificaciones
      }
    },
    [webNotificationsEnabled]
  );

  function handleToggleWebNotifications() {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    if (webNotificationsEnabled) {
      setWebNotificationsEnabled(false);
      return;
    }
    if (Notification.permission === "granted") {
      setWebNotificationsEnabled(true);
      return;
    }
    void Notification.requestPermission().then((perm) => {
      setWebNotificationsEnabled(perm === "granted");
    });
  }

  const loadOnboardingStatus = useCallback(async () => {
    try {
      const statusData = await apiFetch<OnboardingStatus>("/api/v1/workspace/onboarding-status");
      setOnboardingStatus(statusData);
      const dismissed =
        typeof window !== "undefined" &&
        window.localStorage.getItem("mb_ade_onboarding_dismissed") === "1";
      if (statusData.needs_onboarding && !dismissed) {
        setShowOnboarding(true);
      }
    } catch {
      // No bloquear carga principal si falla el chequeo de onboarding
    }
  }, []);

  useEffect(() => {
    void loadProjects();
    void loadActiveInbox();
    void loadOnboardingStatus();
  }, [loadProjects, loadActiveInbox, loadOnboardingStatus]);

  useEffect(() => {
    const onKeyDown = (ev: globalThis.KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        setShowGlobalSearch((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const activeProjectId = activeProject?.id ?? null;
  useEffect(() => {
    if (!activeProjectId) return;
    setAgents([]);
    setConversations([]);
    setMessages([]);
    setRoomMemories([]);
    setApprovals([]);
    setTasks([]);
    setNotes([]);
    setPendingMemory([]);
    setActivity([]);
    setMetrics(null);
    setProviders([]);
    setActiveConv(null);
    setReplyToMsg(null);
    setCreateConvModalMode(null);
    setShowCreateBotModal(false);
    deltaSeqRef.current.clear();
    void loadProjectData(activeProjectId);

    const es = new EventSource(
      `${API_URL}/api/v1/projects/${activeProjectId}/events/stream`,
      { withCredentials: true }
    );

    let chatTimer: ReturnType<typeof setTimeout> | null = null;
    let activityTimer: ReturnType<typeof setTimeout> | null = null;
    let approvalsTimer: ReturnType<typeof setTimeout> | null = null;

    const scheduleChatRefresh = () => {
      if (chatTimer) return;
      chatTimer = setTimeout(() => {
        chatTimer = null;
        void refreshAgentsAndActivity(activeProjectId);
        if (activeConvIdRef.current) {
          void loadMessages(activeProjectId, activeConvIdRef.current);
        }
      }, 280);
    };

    const scheduleActivityRefresh = () => {
      if (activityTimer) return;
      activityTimer = setTimeout(() => {
        activityTimer = null;
        void refreshAgentsAndActivity(activeProjectId);
      }, 250);
    };

    const scheduleApprovalsRefresh = () => {
      if (approvalsTimer) return;
      approvalsTimer = setTimeout(() => {
        approvalsTimer = null;
        void refreshApprovalsAndTasks(activeProjectId);
        void refreshAgentsAndActivity(activeProjectId);
      }, 250);
    };

    const handleMessageDelta = (ev: MessageEvent) => {
      try {
        const data = JSON.parse(ev.data) as {
          conversation_id?: string;
          run_id?: string;
          message_id?: string;
          agent_id?: string;
          seq?: number;
          delta?: string;
          done?: boolean;
        };
        if (!data.message_id || data.conversation_id !== activeConvIdRef.current) {
          return;
        }
        const msgId = data.message_id;
        const seq = typeof data.seq === "number" ? data.seq : 0;
        const lastSeq = deltaSeqRef.current.get(msgId) ?? 0;
        if (seq > 0 && seq <= lastSeq) {
          return;
        }
        if (seq > 0) {
          deltaSeqRef.current.set(msgId, seq);
        }
        const chunk = data.delta ?? "";
        const isDone = Boolean(data.done);

        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.id === msgId);
          if (idx >= 0) {
            const next = [...prev];
            const existing = next[idx];
            next[idx] = {
              ...existing,
              content: `${existing.content}${chunk}`,
              isStreaming: !isDone,
            };
            return next;
          }
          if (!chunk && isDone) return prev;
          return [
            ...prev,
            {
              id: msgId,
              conversation_id: data.conversation_id!,
              sender_type: "agent",
              sender_id: data.agent_id ?? null,
              message_type: "result",
              content: chunk,
              metadata_json: { run_id: data.run_id ?? null, streaming: !isDone },
              created_at: new Date().toISOString(),
              isStreaming: !isDone,
            },
          ];
        });
      } catch {
        // Ignorar delta malformado
      }
    };

    es.addEventListener("message_delta", handleMessageDelta as EventListener);
    es.addEventListener("run_started", scheduleActivityRefresh);
    es.addEventListener("model_request_started", scheduleActivityRefresh);
    es.addEventListener("tool_call_requested", scheduleActivityRefresh);
    es.addEventListener("tool_call_succeeded", scheduleActivityRefresh);
    es.addEventListener("tool_call_failed", scheduleActivityRefresh);
    es.addEventListener("tool_call_completed", scheduleActivityRefresh);
    es.addEventListener("run_completed", scheduleChatRefresh);
    es.addEventListener("run_failed", scheduleChatRefresh);
    es.addEventListener("run_cancelled", scheduleChatRefresh);
    es.addEventListener("agent_handoff_enqueued", scheduleChatRefresh);
    es.addEventListener("agent_handoff_blocked", scheduleChatRefresh);
    es.addEventListener("agent_chain_stopped", scheduleChatRefresh);
    es.addEventListener("conversation_participant_invited", () => {
      void refreshConversations(activeProjectId);
      scheduleChatRefresh();
    });
    es.addEventListener("delegation_created", scheduleApprovalsRefresh);
    es.addEventListener("delegation_resolved", scheduleApprovalsRefresh);
    es.addEventListener("input_requested", (ev) => {
      scheduleApprovalsRefresh();
      void loadActiveInbox();
      triggerWebNotification(
        "Un agente necesita tu respuesta",
        "Abrí la Bandeja Activa para destrabar el agente.",
        { kind: "input_requested", eventData: (ev as MessageEvent).data }
      );
    });
    es.addEventListener("approval_requested", (ev) => {
      scheduleApprovalsRefresh();
      void loadActiveInbox();
      triggerWebNotification(
        "Aprobación pendiente",
        "Un agente solicitó tu confirmación en Multi-Bot ADE.",
        { kind: "approval_requested", eventData: (ev as MessageEvent).data }
      );
    });
    es.addEventListener("approval_decided", () => {
      scheduleApprovalsRefresh();
      void loadActiveInbox();
    });
    es.addEventListener("worktree_summary_ready", (ev) => {
      void loadActiveInbox();
      triggerWebNotification(
        "Cambios listos en Git Worktree",
        "Un agente terminó de modificar código y generó el resumen.",
        { kind: "worktree_summary_ready", eventData: (ev as MessageEvent).data }
      );
    });
    es.addEventListener("memory_proposed", () => void refreshPendingMemory(activeProjectId));
    es.addEventListener("conversation_compacted", () => {
      void refreshConversations(activeProjectId);
      if (activeConvIdRef.current) {
        void loadRoomMemories(activeProjectId, activeConvIdRef.current);
      }
    });
    const coderEventTypes = [
      "coder_task_step",
      "coder_task_delta",
      "coder_task_updated",
      "coder_task_test_completed",
    ] as const;
    for (const eventType of coderEventTypes) {
      es.addEventListener(eventType, (ev) => {
        try {
          const payload = JSON.parse((ev as MessageEvent).data) as Record<string, unknown>;
          const event = { type: eventType, payload };
          for (const listener of Array.from(coderSseListenersRef.current)) {
            listener(event);
          }
        } catch {
          // Ignorar evento coder malformado
        }
      });
    }
    return () => {
      if (chatTimer) clearTimeout(chatTimer);
      if (activityTimer) clearTimeout(activityTimer);
      if (approvalsTimer) clearTimeout(approvalsTimer);
      es.close();
    };
  }, [
    activeProjectId,
    loadProjectData,
    loadMessages,
    loadRoomMemories,
    loadActiveInbox,
    triggerWebNotification,
    refreshAgentsAndActivity,
    refreshApprovalsAndTasks,
    refreshConversations,
    refreshPendingMemory,
  ]);

  useEffect(() => {
    setQuickCommands(loadQuickCommands(activeProjectId));
  }, [activeProjectId]);

  const activeConvId = activeConv?.id ?? null;
  useEffect(() => {
    if (activeProjectId && activeConvId) {
      setRoutingHint(null);
      setReplyToMsg(null);
      setShowAddParticipants(false);
      setShowQuickModels(false);
      setAddParticipantIds([]);
      setShowRoomInstructions(false);
      void loadMessages(activeProjectId, activeConvId);
      void loadRoomMemories(activeProjectId, activeConvId);
    }
  }, [activeProjectId, activeConvId, loadMessages, loadRoomMemories]);

  async function handleCreateProject(name: string) {
    if (!name.trim()) return;
    setError(null);
    try {
      const created = await apiFetch<Project>("/api/v1/projects", {
        method: "POST",
        body: JSON.stringify({ name: name.trim() }),
      });
      setProjects((prev) => [created, ...prev]);
      setActiveProject(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el proyecto");
    }
  }

  async function createDirectConversation(projectId: string, agent: AgentProfile) {
    const conv = await apiFetch<Conversation>(
      `/api/v1/projects/${projectId}/conversations`,
      {
        method: "POST",
        body: JSON.stringify({
          type: "direct",
          title: `Chat con ${agent.name}`,
          agent_ids: [agent.id],
        }),
      }
    );
    setConversations((prev) => [conv, ...prev]);
    setActiveConv(conv);
    setMainView("chat");
    return conv;
  }

  async function handleBotCreated(created: AgentProfile) {
    setAgents((prev) => [...prev, created]);
    if (activeProject) {
      await createDirectConversation(activeProject.id, created);
    }
  }

  async function handleSelectBot(agent: AgentProfile) {
    if (!activeProject) return;
    const existing =
      conversations.find(
        (c) =>
          c.type === "direct" &&
          c.participant_agent_ids.length === 1 &&
          c.participant_agent_ids[0] === agent.id
      ) ||
      conversations.find(
        (c) => c.type === "direct" && c.participant_agent_ids.includes(agent.id)
      );

    if (existing) {
      setActiveConv(existing);
      setMainView("chat");
      return;
    }

    if (openingBotId === agent.id) return;
    setOpeningBotId(agent.id);
    setError(null);
    try {
      await createDirectConversation(activeProject.id, agent);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo abrir el chat 1:1");
    } finally {
      setOpeningBotId(null);
    }
  }

  function handleConversationCreated(conv: Conversation) {
    setConversations((prev) => (prev.some((c) => c.id === conv.id) ? prev : [conv, ...prev]));
    setActiveConv(conv);
    setMainView("chat");
  }

  async function handleAddGroupParticipants(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !activeConv || addParticipantIds.length === 0) return;
    setError(null);
    setAddingParticipants(true);
    try {
      const updated = await apiFetch<Conversation>(
        `/api/v1/projects/${activeProject.id}/conversations/${activeConv.id}/participants`,
        {
          method: "POST",
          body: JSON.stringify({ agent_ids: addParticipantIds }),
        }
      );
      setConversations((prev) =>
        prev.map((c) => (c.id === updated.id ? updated : c))
      );
      setActiveConv(updated);
      setAddParticipantIds([]);
      setShowAddParticipants(false);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudieron añadir agentes a la sala"
      );
    } finally {
      setAddingParticipants(false);
    }
  }

  async function handleUpdateGroupAgentChatSettings(
    nextAllow: boolean,
    nextMaxHops: number,
    nextChatMode?: "natural" | "guided_debate"
  ) {
    if (!activeProject || !currentActiveConv || currentActiveConv.type !== "group") return;
    setUpdatingAgentChatSettings(true);
    setError(null);
    try {
      const updated = await apiFetch<Conversation>(
        `/api/v1/projects/${activeProject.id}/conversations/${currentActiveConv.id}`,
        {
          method: "PATCH",
          body: JSON.stringify({
            allow_agent_to_agent: nextAllow,
            max_agent_hops: nextMaxHops,
            ...(nextChatMode ? { chat_mode: nextChatMode } : {}),
          }),
        }
      );
      setActiveConv(updated);
      setConversations((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "No se pudo actualizar la configuración de diálogo entre agentes"
      );
    } finally {
      setUpdatingAgentChatSettings(false);
    }
  }

  async function handleSaveRoomInstructions(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !currentActiveConv) return;
    setSavingRoomInstructions(true);
    setError(null);
    try {
      const updated = await apiFetch<Conversation>(
        `/api/v1/projects/${activeProject.id}/conversations/${currentActiveConv.id}`,
        {
          method: "PATCH",
          body: JSON.stringify({ instructions: draftRoomInstructions.trim() }),
        }
      );
      setActiveConv(updated);
      setConversations((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
      setShowRoomInstructions(false);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudieron guardar las instrucciones de la sala"
      );
    } finally {
      setSavingRoomInstructions(false);
    }
  }

  async function handleAddRoomMemory(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !currentActiveConv || !newRoomMemory.trim()) return;
    setSavingRoomMemory(true);
    setError(null);
    try {
      const created = await apiFetch<ConversationMemoryItem>(
        `/api/v1/projects/${activeProject.id}/conversations/${currentActiveConv.id}/memories`,
        {
          method: "POST",
          body: JSON.stringify({ content: newRoomMemory.trim() }),
        }
      );
      setRoomMemories((prev) => [...prev, created]);
      setNewRoomMemory("");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudo guardar la memoria de la sala"
      );
    } finally {
      setSavingRoomMemory(false);
    }
  }

  async function handleDeleteRoomMemory(memoryId: string) {
    if (!activeProject || !currentActiveConv) return;
    setError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${activeProject.id}/conversations/${currentActiveConv.id}/memories/${memoryId}`,
        { method: "DELETE" }
      );
      setRoomMemories((prev) => prev.filter((m) => m.id !== memoryId));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudo eliminar la memoria de la sala"
      );
    }
  }

  async function handleImportContextFromRoom(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !currentActiveConv || !importSourceConvId) return;
    setImportingContext(true);
    setError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${activeProject.id}/conversations/${currentActiveConv.id}/import-context`,
        {
          method: "POST",
          body: JSON.stringify({ source_conversation_id: importSourceConvId }),
        }
      );
      setImportSourceConvId("");
      setShowImportContext(false);
      await loadRoomMemories(activeProject.id, currentActiveConv.id);
      await refreshConversations(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo importar el contexto");
    } finally {
      setImportingContext(false);
    }
  }

  function handleSelectGlobalSearchResult(result: GlobalSearchResult) {
    const targetProject = projects.find((p) => p.id === result.project_id);
    if (targetProject && targetProject.id !== activeProject?.id) {
      setActiveProject(targetProject);
    }
    if (result.kind === "board_note") {
      setMainView("chat");
      setRightTab("board");
      setRightPanelOpen(true);
    } else if (result.kind === "worktree") {
      setMainView("settings");
    } else if (result.conversation_id) {
      setMainView("chat");
      const foundConv = conversations.find((c) => c.id === result.conversation_id);
      if (foundConv) setActiveConv(foundConv);
    }
  }

  async function handleStopConversationChain() {
    if (!activeProject || !currentActiveConv) return;
    setStoppingChain(true);
    setError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${activeProject.id}/conversations/${currentActiveConv.id}/stop-chain`,
        { method: "POST" }
      );
      await loadMessages(activeProject.id, currentActiveConv.id);
      await refreshAgentsAndActivity(activeProject.id);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "No se pudo detener la charla entre agentes"
      );
    } finally {
      setStoppingChain(false);
    }
  }

  async function handleUploadFiles(files: FileList | File[]) {
    if (!activeProject || !activeConv) return;
    setUploadingAttachment(true);
    setError(null);
    try {
      const uploaded: MessageAttachment[] = [];
      for (const f of Array.from(files)) {
        const item = await apiUploadFile(activeProject.id, f, activeConv.id);
        uploaded.push({
          path: item.path,
          name: item.name,
          size_bytes: item.size_bytes,
          mime_type: f.type || "",
        });
      }
      setPendingAttachments((prev) => [...prev, ...uploaded]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo subir el archivo");
    } finally {
      setUploadingAttachment(false);
    }
  }

  async function handleSendMessage(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !activeConv) return;
    if (!draftMsg.trim() && pendingAttachments.length === 0) return;
    setError(null);
    const content = draftMsg.trim() || "Revisá los archivos adjuntos.";
    const attachmentsSnapshot = [...pendingAttachments];
    const replyTarget = replyToMsg;
    const tempId = `optimistic-${crypto.randomUUID()}`;
    const optimisticMsg: ChatMessage = {
      id: tempId,
      conversation_id: activeConv.id,
      reply_to_message_id: replyTarget?.id ?? null,
      sender_type: "user",
      sender_id: null,
      message_type: "chat",
      content,
      metadata_json: attachmentsSnapshot.length ? { attachments: attachmentsSnapshot } : {},
      created_at: new Date().toISOString(),
    };
    setDraftMsg("");
    setPendingAttachments([]);
    setReplyToMsg(null);
    setMessages((prev) => [...prev, optimisticMsg]);
    try {
      const res = await apiFetch<PostMessageResult>(
        `/api/v1/projects/${activeProject.id}/conversations/${activeConv.id}/messages`,
        {
          method: "POST",
          headers: { "Idempotency-Key": crypto.randomUUID() },
          body: JSON.stringify({
            content,
            reply_to_message_id: replyTarget?.id ?? null,
            attachments: attachmentsSnapshot,
          }),
        }
      );
      setMessages((prev) => {
        const withoutTemp = prev.filter((m) => m.id !== tempId);
        if (withoutTemp.some((m) => m.id === res.message.id)) {
          return withoutTemp;
        }
        return [...withoutTemp, res.message];
      });
      if (res.enqueued_run_ids.length === 0 && res.routing_reason === "no_mention_or_coordinator") {
        setRoutingHint(
          "Ningún agente intervino: mencioná con @slug, @todos, respondé un mensaje o definí un coordinador."
        );
      } else {
        setRoutingHint(null);
      }
      void refreshAgentsAndActivity(activeProject.id);
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== tempId));
      setDraftMsg(content);
      setReplyToMsg(replyTarget);
      setError(err instanceof Error ? err.message : "No se pudo enviar el mensaje");
    }
  }

  async function handleDecision(appr: ApprovalItem, decision: "approved" | "rejected") {
    if (!activeProject) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/approvals/${appr.id}/decide`, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          decision,
          expected_args_sha256: appr.args_sha256,
        }),
      });
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo registrar la decisión");
    }
  }

  async function handleCancelRun(runId: string) {
    if (!activeProject) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/runs/${runId}/cancel`, {
        method: "POST",
      });
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo cancelar la corrida");
    }
  }

  async function handleCancelActiveRuns() {
    if (!activeProject) return;
    setError(null);
    try {
      const freshRuns = await apiFetch<ActivityRunSummary[]>(
        `/api/v1/projects/${activeProject.id}/runs`
      );
      const cancellable = freshRuns.filter((r) =>
        ["queued", "running", "awaiting_approval", "awaiting_input", "awaiting_subrun"].includes(
          r.status
        )
      );
      if (cancellable.length === 0) return;
      await Promise.all(
        cancellable.map((r) =>
          apiFetch(`/api/v1/projects/${activeProject.id}/runs/${r.id}/cancel`, {
            method: "POST",
          })
        )
      );
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudieron cancelar las corridas activas");
    }
  }

  async function handleRespondTask(taskId: string) {
    if (!activeProject) return;
    const text = (taskResponses[taskId] || "").trim();
    if (!text) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/tasks/${taskId}/respond`, {
        method: "POST",
        body: JSON.stringify({ response_text: text }),
      });
      setTaskResponses((prev) => ({ ...prev, [taskId]: "" }));
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo enviar la respuesta");
    }
  }

  async function handleCreateTask(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !newTaskTitle.trim()) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/tasks`, {
        method: "POST",
        body: JSON.stringify({ title: newTaskTitle.trim() }),
      });
      setNewTaskTitle("");
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear la tarea");
    }
  }

  async function handleCreateNote(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !noteTitle.trim() || !noteContent.trim()) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/board/notes`, {
        method: "POST",
        body: JSON.stringify({
          kind: noteKind,
          title: noteTitle.trim(),
          content: noteContent.trim(),
        }),
      });
      setNoteTitle("");
      setNoteContent("");
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo guardar la nota");
    }
  }

  async function handleDeleteNote(note: BoardNoteItem) {
    if (!activeProject) return;
    const ok = await confirm({
      title: "Eliminar nota",
      message: `¿Eliminar la nota "${note.title}" del board?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/board/notes/${note.id}`, {
        method: "DELETE",
      });
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo eliminar la nota");
    }
  }

  async function handleDeleteProject(project: Project) {
    const ok = await confirm({
      title: "Eliminar proyecto",
      message: `¿Eliminar el proyecto "${project.name}" y todo su historial?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${project.id}`, { method: "DELETE" });
      const remaining = projects.filter((p) => p.id !== project.id);
      setProjects(remaining);
      if (activeProject?.id === project.id) {
        setActiveProject(remaining[0] || null);
        setActiveConv(null);
        setMessages([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo eliminar el proyecto");
    }
  }

  async function handleDeleteConversation(conv: Conversation) {
    if (!activeProject) return;
    const ok = await confirm({
      title: "Eliminar conversación",
      message: `¿Eliminar la conversación "${conv.title}"?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${activeProject.id}/conversations/${conv.id}`,
        { method: "DELETE" }
      );
      const remaining = conversations.filter((c) => c.id !== conv.id);
      setConversations(remaining);
      if (activeConv?.id === conv.id) {
        setActiveConv(remaining[0] || null);
        setMessages([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo eliminar la conversación");
    }
  }

  async function handleDeleteAgent(agent: AgentProfile) {
    if (!activeProject) return;
    const ok = await confirm({
      title: "Eliminar agente",
      message: `¿Eliminar el agente "${agent.name}" (@${agent.slug})?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${activeProject.id}/agents/${agent.id}`,
        { method: "DELETE" }
      );
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo eliminar el agente");
    }
  }

  async function handleRenameProject(project: Project) {
    const raw = await prompt({
      title: "Renombrar proyecto",
      message: "Ingresá el nuevo nombre del proyecto:",
      defaultValue: project.name,
      confirmLabel: "Guardar",
    });
    const nextName = raw?.trim();
    if (!nextName || nextName === project.name) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${project.id}`, {
        method: "PATCH",
        body: JSON.stringify({ name: nextName }),
      });
      await loadProjects();
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo renombrar el proyecto");
    }
  }

  async function handleRenameConversation(conv: Conversation) {
    if (!activeProject) return;
    const raw = await prompt({
      title: "Renombrar conversación",
      message: "Ingresá el nuevo nombre de la conversación:",
      defaultValue: conv.title,
      confirmLabel: "Guardar",
    });
    const nextTitle = raw?.trim();
    if (!nextTitle || nextTitle === conv.title) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/conversations/${conv.id}`, {
        method: "PATCH",
        body: JSON.stringify({ title: nextTitle }),
      });
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo renombrar la conversación");
    }
  }

  const [editingBot, setEditingBot] = useState<AgentProfile | null>(null);

  async function handleRenameAgent(agent: AgentProfile) {
    setEditingBot(agent);
  }

  function handleReplyToMessage(msg: ChatMessage) {
    setReplyToMsg(msg);
    setTimeout(() => {
      chatInputRef.current?.focus();
    }, 0);
  }

  const messagesById = useMemo(
    () => Object.fromEntries(messages.map((m) => [m.id, m])),
    [messages]
  );

  const toolExecutionsByRunId = useMemo(
    () => Object.fromEntries(activity.map((r) => [r.id, r.tool_executions])),
    [activity]
  );

  const visibleMessagesWithSteps = useMemo(() => {
    const completedRunIds = new Set<string>();
    const stepsByRunId = new Map<string, ChatMessage[]>();

    for (const m of messages) {
      const runId =
        typeof m.metadata_json?.run_id === "string" ? m.metadata_json.run_id : null;
      if (!runId) continue;
      if (m.message_type === "result") {
        completedRunIds.add(runId);
      } else if (m.message_type === "progress_ack") {
        const list = stepsByRunId.get(runId) ?? [];
        list.push(m);
        stepsByRunId.set(runId, list);
      }
    }

    const items: Array<{ message: ChatMessage; steps: ChatMessage[] }> = [];
    for (const m of messages) {
      const runId =
        typeof m.metadata_json?.run_id === "string" ? m.metadata_json.run_id : null;
      if (m.message_type === "progress_ack" && runId && completedRunIds.has(runId)) {
        continue;
      }
      const attachedSteps =
        m.message_type === "result" && runId ? stepsByRunId.get(runId) ?? [] : [];
      items.push({ message: m, steps: attachedSteps });
    }
    return items;
  }, [messages]);

  const activeParticipants = (activeConv?.participant_agent_ids || [])
    .map((id) => agentsById[id])
    .filter(Boolean);

  const availableAgentsToAdd = useMemo(() => {
    if (!activeConv || activeConv.type !== "group") return [];
    const currentSet = new Set(activeConv.participant_agent_ids);
    return agents.filter((a) => !currentSet.has(a.id));
  }, [activeConv, agents]);

  const slashMatch = useMemo(() => {
    const trimmed = draftMsg.trimStart();
    if (!trimmed.startsWith("/") || /\s/.test(trimmed)) return null;
    return trimmed.slice(1).toLowerCase();
  }, [draftMsg]);

  const matchingSlashCommands = useMemo(() => {
    if (slashMatch === null) return [];
    return quickCommands.filter(
      (c) =>
        c.command.includes(slashMatch) ||
        c.description.toLowerCase().includes(slashMatch)
    );
  }, [slashMatch, quickCommands]);

  useEffect(() => {
    setSlashSelectedIdx(0);
  }, [slashMatch]);

  function handleApplyQuickCommand(cmd: QuickCommand) {
    const expanded = expandQuickCommand(cmd, {
      projectName: activeProject?.name,
      roomTitle: activeConv?.title,
      isGroupRoom: activeConv?.type === "group",
      participantSlugs: activeParticipants.map((a) => a.slug),
    });
    setDraftMsg(expanded);
    setTimeout(() => {
      chatInputRef.current?.focus();
    }, 0);
  }

  function handleChatInputKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (matchingSlashCommands.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSlashSelectedIdx((prev) => (prev + 1) % matchingSlashCommands.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSlashSelectedIdx(
        (prev) => (prev - 1 + matchingSlashCommands.length) % matchingSlashCommands.length
      );
    } else if (e.key === "Tab" || e.key === "Enter") {
      e.preventDefault();
      const chosen = matchingSlashCommands[slashSelectedIdx] ?? matchingSlashCommands[0];
      if (chosen) handleApplyQuickCommand(chosen);
    } else if (e.key === "Escape") {
      e.preventDefault();
      setDraftMsg("");
    }
  }

  const thinkingParticipants = activeParticipants.filter(
    (a) => a.observable_status === "thinking" || a.observable_status === "working"
  );

  const agentSlugs = useMemo(() => agents.map((a) => a.slug), [agents]);
  const knownSlugSet = useMemo(
    () => new Set(agentSlugs.map((s) => s.toLowerCase())),
    [agentSlugs]
  );
  const draftSegments = useMemo(
    () => parseMentionSegments(draftMsg, knownSlugSet),
    [draftMsg, knownSlugSet]
  );

  const visibleNotes =
    noteFilter === "all" ? notes : notes.filter((n) => n.kind === noteFilter);

  const currentActiveConv =
    conversations.find((c) => c.id === activeConv?.id) ?? activeConv;

  const hasActiveConvChain = Boolean(
    currentActiveConv &&
      activity.some(
        (r) =>
          r.conversation_id === currentActiveConv.id &&
          (r.status === "queued" || r.status === "running")
      )
  );

  const activeConvInviteApprovals = useMemo(() => {
    if (!currentActiveConv) return [];
    return approvals.filter((appr) => {
      if (appr.status !== "pending") return false;
      if (appr.tool_name !== "conversation" || appr.action_name !== "invite_agent") {
        return false;
      }
      const argsConvId = appr.redacted_args_json?.conversation_id;
      if (typeof argsConvId === "string") {
        return argsConvId === currentActiveConv.id;
      }
      const run = activity.find((r) => r.id === appr.run_id);
      return run?.conversation_id === currentActiveConv.id;
    });
  }, [approvals, activity, currentActiveConv]);

  const directSingleBot =
    currentActiveConv?.type === "direct" && activeParticipants.length === 1
      ? activeParticipants[0]
      : null;

  const inspectorBadgeCount = pendingHumanCount + pendingMemory.length;

  return (
    <div className="h-screen overflow-hidden flex bg-canvas text-foreground">
      {/* Sidebar Izquierda Limpia */}
      <WorkspaceSidebar
        collapsed={sidebarCollapsed}
        width={sidebarWidth}
        onWidthChange={setSidebarWidth}
        mobileOpen={mobileSidebarOpen}
        mainView={mainView}
        projects={projects}
        activeProject={activeProject}
        agents={agents}
        conversations={conversations}
        activeConv={currentActiveConv}
        error={error}
        onDismissError={() => setError(null)}
        onCollapseDesktop={() => setSidebarCollapsed(true)}
        onCloseMobile={() => setMobileSidebarOpen(false)}
        onOpenSearch={() => setShowGlobalSearch(true)}
        onSelectProject={(p) => {
          setActiveProject(p);
          setActiveConv(null);
        }}
        onCreateProject={handleCreateProject}
        onRenameProject={handleRenameProject}
        onDeleteProject={handleDeleteProject}
        onOpenCreateBotModal={() => setShowCreateBotModal(true)}
        onSelectBot={handleSelectBot}
        onRenameAgent={handleRenameAgent}
        onDeleteAgent={handleDeleteAgent}
        onOpenCreateConversationModal={() =>
          setCreateConvModalMode(agents.length >= 2 ? "group" : "direct")
        }
        onSelectConversation={(c) => {
          setActiveConv(c);
          setMainView("chat");
        }}
        onRenameConversation={handleRenameConversation}
        onDeleteConversation={handleDeleteConversation}
      />

      {/* Columna Central + Panel Derecho */}
      <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
        {/* Top bar minimalista */}
        <header className="h-12 shrink-0 border-b border-border-subtle bg-surface/90 px-3 sm:px-4 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <button
              type="button"
              aria-label="Abrir menú lateral"
              onClick={() => setMobileSidebarOpen(true)}
              className="lg:hidden rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
            >
              <Menu className="h-4 w-4" aria-hidden="true" />
            </button>

            {sidebarCollapsed && (
              <button
                type="button"
                aria-label="Expandir barra lateral"
                title="Mostrar barra lateral"
                onClick={() => setSidebarCollapsed(false)}
                className="hidden lg:inline-flex rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
              >
                <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
              </button>
            )}

            {mainView === "coder" ? (
              <div className="flex items-center gap-2.5 min-w-0">
                <button
                  type="button"
                  onClick={() => setMainView("chat")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-xs font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer shrink-0"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Volver al chat</span>
                </button>
                <span className="text-xs font-semibold text-foreground truncate">
                  Modo Coder{activeProject ? ` · ${activeProject.name}` : ""}
                </span>
                <button
                  type="button"
                  aria-label="Información sobre Modo Coder"
                  title="Información sobre Modo Coder"
                  onClick={() => setInfoTabId("coder")}
                  className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                >
                  <Info className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ) : mainView === "workflows" ? (
              <div className="flex items-center gap-2.5 min-w-0">
                <button
                  type="button"
                  onClick={() => setMainView("chat")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-xs font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer shrink-0"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Volver al chat</span>
                </button>
                <span className="text-xs font-semibold text-foreground truncate">
                  Flujos de trabajo{activeProject ? ` · ${activeProject.name}` : ""}
                </span>
                <button
                  type="button"
                  aria-label="Información sobre Flujos de trabajo"
                  title="Información sobre Flujos de trabajo"
                  onClick={() => setInfoTabId("workflows")}
                  className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                >
                  <Info className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ) : mainView === "settings" ? (
              <div className="flex items-center gap-2.5 min-w-0">
                <button
                  type="button"
                  onClick={() => setMainView("chat")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-xs font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer shrink-0"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Volver al chat</span>
                </button>
                <span className="text-xs font-semibold text-foreground truncate">
                  Configuración{activeProject ? ` · ${activeProject.name}` : ""}
                </span>
                <button
                  type="button"
                  aria-label="Información sobre Settings"
                  title="Información sobre Settings"
                  onClick={() => setInfoTabId("settings")}
                  className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                >
                  <Info className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ) : (
              <div className="flex items-center gap-2 min-w-0">
                {directSingleBot ? (
                  <BotAvatar
                    slug={directSingleBot.slug}
                    name={directSingleBot.name}
                    color={directSingleBot.avatar_color}
                    shape={directSingleBot.avatar_shape}
                    status={directSingleBot.observable_status}
                    showStatus
                    size="sm"
                  />
                ) : currentActiveConv ? (
                  <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-elevated border border-border-subtle text-muted shrink-0">
                    <Users className="h-3.5 w-3.5" aria-hidden="true" />
                  </span>
                ) : null}

                <div className="flex items-center gap-1.5 min-w-0 text-xs">
                  <span className="text-muted hidden sm:inline shrink-0">
                    {directSingleBot ? "Bots" : currentActiveConv ? "Hilos" : "Workspace"}
                  </span>
                  {currentActiveConv && (
                    <span className="text-muted hidden sm:inline shrink-0">/</span>
                  )}
                  <span className="font-semibold text-foreground truncate">
                    {directSingleBot
                      ? directSingleBot.name
                      : currentActiveConv?.title || "Seleccioná o creá una conversación"}
                  </span>
                  {currentActiveConv?.type === "group" && activeParticipants.length > 0 && (
                    <span className="hidden md:inline font-mono text-[11px] text-muted truncate">
                      ({activeParticipants.map((a) => `@${a.slug}`).join(", ")})
                    </span>
                  )}
                </div>

                <button
                  type="button"
                  aria-label="Información sobre Chat"
                  title="Información sobre Chat"
                  onClick={() => setInfoTabId("chat")}
                  className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                >
                  <Info className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => {
                void loadActiveInbox();
                setShowActiveInbox(true);
              }}
              aria-label="Abrir bandeja activa"
              title="Bandeja activa global"
              className="relative inline-flex items-center gap-1.5 rounded-xl border border-border-subtle bg-elevated/80 px-2.5 py-1.5 text-xs font-medium text-secondary hover:text-foreground hover:border-border-strong transition-colors cursor-pointer"
            >
              <Bell className="h-3.5 w-3.5" aria-hidden="true" />
              {(activeInbox?.total_pending ?? 0) > 0 && (
                <span className="rounded-full bg-amber-500 px-1.5 py-0.25 font-mono text-[10px] font-bold text-white">
                  {activeInbox?.total_pending}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={() => setMainView((v) => (v === "coder" ? "chat" : "coder"))}
              aria-pressed={mainView === "coder"}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                mainView === "coder"
                  ? "border-border-strong bg-elevated text-foreground"
                  : "border-border-subtle bg-elevated/80 text-secondary hover:text-foreground hover:border-border-strong"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Coder</span>
            </button>

            <button
              type="button"
              onClick={() => setMainView((v) => (v === "workflows" ? "chat" : "workflows"))}
              aria-pressed={mainView === "workflows"}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                mainView === "workflows"
                  ? "border-border-strong bg-elevated text-foreground"
                  : "border-border-subtle bg-elevated/80 text-secondary hover:text-foreground hover:border-border-strong"
              }`}
            >
              <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Flujos</span>
            </button>

            <button
              type="button"
              onClick={() => setMainView((v) => (v === "settings" ? "chat" : "settings"))}
              aria-pressed={mainView === "settings"}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                mainView === "settings"
                  ? "border-border-strong bg-elevated text-foreground"
                  : "border-border-subtle bg-elevated/80 text-secondary hover:text-foreground hover:border-border-strong"
              }`}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Configurar</span>
            </button>

            <ThemeToggle />

            {mainView === "chat" && (
              <button
                type="button"
                aria-label="Alternar panel derecho"
                aria-pressed={rightPanelOpen}
                title={rightPanelOpen ? "Ocultar panel derecho" : "Mostrar panel derecho"}
                onClick={() => setRightPanelOpen((v) => !v)}
                className={`relative inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  rightPanelOpen
                    ? "border-border-strong bg-elevated text-foreground"
                    : "border-border-subtle bg-elevated/80 text-secondary hover:text-foreground hover:border-border-strong"
                }`}
              >
                {rightPanelOpen ? (
                  <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <PanelRight className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {inspectorBadgeCount > 0 && (
                  <span className="rounded-full bg-amber-500 px-1.5 py-0.25 font-mono text-[10px] font-bold text-white">
                    {inspectorBadgeCount}
                  </span>
                )}
              </button>
            )}
          </div>
        </header>

        {/* Área principal: Coder, Flujos, Settings full-width o Chat + Panel Derecho */}
        {mainView === "coder" && activeProject ? (
          <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-canvas">
            <CoderWorkspaceView
              projectId={activeProject.id}
              agents={agents}
              providers={providers}
              subscribeCoderSse={subscribeCoderSse}
              onError={setError}
            />
          </div>
        ) : mainView === "workflows" && activeProject ? (
          <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-canvas">
            <WorkflowsStudio
              projectId={activeProject.id}
              agents={agents}
              conversations={conversations}
              providers={providers}
              onRefreshProject={() => loadProjectData(activeProject.id)}
              onError={setError}
            />
          </div>
        ) : mainView === "settings" && activeProject ? (
          <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-canvas/30">
            <SettingsPanel
              projectId={activeProject.id}
              project={activeProject}
              agents={agents}
              agentPresets={agentPresets}
              onRefreshAgents={() => loadProjectData(activeProject.id)}
              onProjectUpdated={(updated) => {
                setActiveProject(updated);
                setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
              }}
              onOpenOnboarding={() => setShowOnboarding(true)}
              onError={setError}
            />
          </div>
        ) : (
          <div className="flex-1 min-h-0 flex overflow-hidden">
            {/* Centro: Chat Editorial */}
            <main className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden bg-canvas">
              {/* Barra contextual discreta de sala */}
              {currentActiveConv && (
                <div className="shrink-0 border-b border-border-subtle bg-surface/50 px-3 sm:px-4 py-1.5 text-xs">
                  <div className="w-full flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {currentActiveConv.type === "group" && (
                        <>
                          <select
                            aria-label="Modo de conversación grupal"
                            disabled={updatingAgentChatSettings}
                            value={currentActiveConv.chat_mode || "natural"}
                            onChange={(e) =>
                              void handleUpdateGroupAgentChatSettings(
                                Boolean(currentActiveConv.allow_agent_to_agent),
                                currentActiveConv.max_agent_hops ?? 6,
                                e.target.value as "natural" | "guided_debate"
                              )
                            }
                            className="rounded-lg border border-border-subtle bg-surface px-2 py-1 text-[11px] text-secondary focus:outline-none focus:border-border-strong"
                          >
                            <option value="natural">Equipo natural</option>
                            <option value="guided_debate">Debate guiado</option>
                          </select>
                          <button
                            type="button"
                            disabled={updatingAgentChatSettings}
                            onClick={() =>
                              void handleUpdateGroupAgentChatSettings(
                                !currentActiveConv.allow_agent_to_agent,
                                currentActiveConv.max_agent_hops ?? 6
                              )
                            }
                            title="Permite que los agentes se consulten entre sí en la sala"
                            className={`inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-50 ${
                              currentActiveConv.allow_agent_to_agent
                                ? "border-emerald-300/70 bg-emerald-50 text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-500/10 dark:text-emerald-300"
                                : "border-border-subtle bg-surface text-secondary hover:border-border-strong"
                            }`}
                          >
                            <span
                              className={`inline-block h-1.5 w-1.5 rounded-full ${
                                currentActiveConv.allow_agent_to_agent
                                  ? "bg-emerald-500"
                                  : "bg-muted"
                              }`}
                              aria-hidden="true"
                            />
                            <span>
                              Diálogo: {currentActiveConv.allow_agent_to_agent ? "ON" : "OFF"}
                            </span>
                          </button>
                          {currentActiveConv.allow_agent_to_agent && (
                            <select
                              aria-label="Límite de turnos entre agentes"
                              disabled={updatingAgentChatSettings}
                              value={currentActiveConv.max_agent_hops ?? 6}
                              onChange={(e) =>
                                void handleUpdateGroupAgentChatSettings(true, Number(e.target.value))
                              }
                              className="rounded-lg border border-border-subtle bg-surface px-2 py-1 text-[11px] text-secondary focus:outline-none focus:border-border-strong"
                            >
                              {[4, 6, 8, 12, 16, 24].map((n) => (
                                <option key={n} value={n}>
                                  Máx. {n} turnos
                                </option>
                              ))}
                            </select>
                          )}
                        </>
                      )}
                      {hasActiveConvChain && (
                        <button
                          type="button"
                          disabled={stoppingChain}
                          onClick={() => void handleStopConversationChain()}
                          className="inline-flex items-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/40 dark:bg-red-500/10 px-2 py-1 text-[11px] font-semibold text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer disabled:opacity-50"
                        >
                          <StopCircle className="h-3 w-3" aria-hidden="true" />
                          <span>{stoppingChain ? "Deteniendo..." : "Detener charla"}</span>
                        </button>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setShowQuickModels((v) => !v);
                          setShowRoomInstructions(false);
                          setShowRoomMemories(false);
                          setShowImportContext(false);
                          setShowAddParticipants(false);
                        }}
                        title="Cambiar rápidamente el modelo o proveedor de cada agente en esta sala"
                        className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                          showQuickModels
                            ? "border-border-strong bg-elevated text-foreground"
                            : "border-border-subtle bg-surface text-secondary hover:text-foreground"
                        }`}
                      >
                        <Cpu className="h-3 w-3" aria-hidden="true" />
                        <span>Modelos</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setDraftRoomInstructions(currentActiveConv.instructions ?? "");
                          setShowRoomInstructions((v) => !v);
                          setShowQuickModels(false);
                          setShowRoomMemories(false);
                          setShowImportContext(false);
                          setShowAddParticipants(false);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                          showRoomInstructions || currentActiveConv.instructions
                            ? "border-border-strong bg-elevated text-foreground"
                            : "border-border-subtle bg-surface text-secondary hover:text-foreground"
                        }`}
                      >
                        <Pencil className="h-3 w-3" aria-hidden="true" />
                        <span>Instrucciones</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setShowRoomMemories((v) => !v);
                          setShowRoomInstructions(false);
                          setShowQuickModels(false);
                          setShowImportContext(false);
                          setShowAddParticipants(false);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                          showRoomMemories || roomMemories.length > 0
                            ? "border-border-strong bg-elevated text-foreground"
                            : "border-border-subtle bg-surface text-secondary hover:text-foreground"
                        }`}
                      >
                        <Brain className="h-3 w-3" aria-hidden="true" />
                        <span>Memorias ({roomMemories.length})</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setShowImportContext((v) => !v);
                          setShowRoomMemories(false);
                          setShowRoomInstructions(false);
                          setShowQuickModels(false);
                          setShowAddParticipants(false);
                        }}
                        title="Importar resumen y memorias de otra sala"
                        className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-surface px-2 py-1 text-[11px] font-medium text-secondary hover:text-foreground transition-colors cursor-pointer"
                      >
                        <Import className="h-3 w-3" aria-hidden="true" />
                        <span>Importar contexto</span>
                      </button>
                      {currentActiveConv.type === "group" && (
                        <button
                          type="button"
                          onClick={() => {
                            setShowAddParticipants((v) => !v);
                            setShowRoomMemories(false);
                            setShowRoomInstructions(false);
                            setShowQuickModels(false);
                            setShowImportContext(false);
                            setAddParticipantIds([]);
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-surface px-2 py-1 text-[11px] font-medium text-secondary hover:text-foreground transition-colors cursor-pointer"
                        >
                          <UserPlus className="h-3 w-3" aria-hidden="true" />
                          <span>{showAddParticipants ? "Cerrar" : "Añadir agente"}</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Sub-paneles desplegables */}
                  <div className="max-w-3xl mx-auto">
                    {showImportContext && (
                      <form
                        onSubmit={handleImportContextFromRoom}
                        className="mt-2 pt-2 border-t border-border-subtle flex flex-wrap items-center gap-2"
                      >
                        <select
                          aria-label="Sala origen para importar contexto"
                          value={importSourceConvId}
                          onChange={(e) => setImportSourceConvId(e.target.value)}
                          className={`flex-1 min-w-[200px] ${inputBase}`}
                        >
                          <option value="">
                            Elegí otra sala para traer su resumen y memorias...
                          </option>
                          {conversations
                            .filter((c) => c.id !== currentActiveConv.id)
                            .map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.title} ({c.type === "group" ? "Grupal" : "1:1"})
                              </option>
                            ))}
                        </select>
                        <button
                          type="submit"
                          disabled={importingContext || !importSourceConvId}
                          className="rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
                        >
                          {importingContext ? "Importando..." : "Importar"}
                        </button>
                      </form>
                    )}

                    {showRoomInstructions && (
                      <form
                        onSubmit={handleSaveRoomInstructions}
                        className="mt-2 pt-2 border-t border-border-subtle space-y-2"
                      >
                        <p className="text-xs font-medium text-secondary">
                          Propósito e instrucciones compartidas de esta sala (se inyectan en el
                          contexto dinámico):
                        </p>
                        <textarea
                          aria-label="Editar instrucciones de la sala"
                          value={draftRoomInstructions}
                          onChange={(e) => setDraftRoomInstructions(e.target.value)}
                          rows={3}
                          placeholder="Ej: Estamos diseñando el módulo de pagos con FastAPI + Postgres 18..."
                          className={`w-full ${inputBase}`}
                        />
                        <div className="flex items-center gap-2">
                          <button
                            type="submit"
                            disabled={savingRoomInstructions}
                            className="rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
                          >
                            {savingRoomInstructions ? "Guardando..." : "Guardar instrucciones"}
                          </button>
                          <button
                            type="button"
                            onClick={() => setShowRoomInstructions(false)}
                            className="rounded-xl border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-secondary hover:bg-canvas cursor-pointer"
                          >
                            Cancelar
                          </button>
                        </div>
                      </form>
                    )}

                    {showRoomMemories && (
                      <div className="mt-2 pt-2 border-t border-border-subtle space-y-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <p className="text-xs font-medium text-secondary">
                            Memorias compartidas de la sala (visibles para todos los participantes):
                          </p>
                          <button
                            type="button"
                            onClick={() => setShowRoomMemories(false)}
                            className="text-xs text-muted hover:text-foreground cursor-pointer"
                          >
                            Cerrar
                          </button>
                        </div>
                        <form onSubmit={handleAddRoomMemory} className="flex gap-2">
                          <input
                            aria-label="Nueva memoria compartida de sala"
                            value={newRoomMemory}
                            onChange={(e) => setNewRoomMemory(e.target.value)}
                            maxLength={500}
                            placeholder="Agregar decisión o dato durable de esta sala (máx. 500 chars)..."
                            className={`flex-1 ${inputBase}`}
                          />
                          <button
                            type="submit"
                            disabled={savingRoomMemory || !newRoomMemory.trim()}
                            className="rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
                          >
                            Guardar
                          </button>
                        </form>
                        {roomMemories.length === 0 ? (
                          <p className="text-xs text-muted">
                            Aún no hay memorias en esta sala. Los agentes también pueden guardar
                            decisiones con <code className="font-mono">conversation.remember</code>.
                          </p>
                        ) : (
                          <ul className="space-y-1.5 max-h-44 overflow-y-auto scrollbar-thin">
                            {roomMemories.map((mem) => {
                              const authorAgent = mem.author_id ? agentsById[mem.author_id] : null;
                              return (
                                <li
                                  key={mem.id}
                                  className="flex items-start justify-between gap-2 rounded-xl border border-border-subtle bg-surface px-3 py-2 text-xs"
                                >
                                  <div className="min-w-0 space-y-0.5">
                                    <p className="text-foreground whitespace-pre-wrap">
                                      {mem.content}
                                    </p>
                                    <p className="font-mono text-[11px] text-muted">
                                      {authorAgent
                                        ? `por @${authorAgent.slug}`
                                        : mem.author_type === "user"
                                        ? "por usuario"
                                        : "sistema"}
                                    </p>
                                  </div>
                                  <button
                                    type="button"
                                    aria-label="Eliminar memoria de sala"
                                    onClick={() => void handleDeleteRoomMemory(mem.id)}
                                    className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 dark:hover:bg-red-500/10 transition-colors cursor-pointer shrink-0"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                    )}

                    {currentActiveConv.type === "group" && showAddParticipants && (
                      <form
                        onSubmit={handleAddGroupParticipants}
                        className="mt-2 pt-2 border-t border-border-subtle space-y-2"
                      >
                        {availableAgentsToAdd.length === 0 ? (
                          <p className="text-xs text-muted">
                            Todos los agentes del proyecto ya participan en esta sala.
                          </p>
                        ) : (
                          <>
                            <p className="text-xs text-secondary font-medium">
                              Seleccioná uno o más agentes para sumar a esta sala:
                            </p>
                            <div className="flex flex-wrap gap-2">
                              {availableAgentsToAdd.map((a) => {
                                const checked = addParticipantIds.includes(a.id);
                                const color = getAgentColor(a.slug || a.id);
                                return (
                                  <label
                                    key={a.id}
                                    className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs cursor-pointer transition-colors ${
                                      checked
                                        ? `${color.chip} font-semibold`
                                        : "border-border-subtle bg-surface text-secondary hover:border-border-strong"
                                    }`}
                                  >
                                    <input
                                      type="checkbox"
                                      checked={checked}
                                      onChange={() =>
                                        setAddParticipantIds((prev) =>
                                          prev.includes(a.id)
                                            ? prev.filter((id) => id !== a.id)
                                            : [...prev, a.id]
                                        )
                                      }
                                    />
                                    <BotAvatar
                                      slug={a.slug}
                                      name={a.name}
                                      color={a.avatar_color}
                                      shape={a.avatar_shape}
                                      size="xs"
                                    />
                                    <span>
                                      {a.name} (@{a.slug})
                                    </span>
                                  </label>
                                );
                              })}
                            </div>
                            <button
                              type="submit"
                              disabled={addingParticipants || addParticipantIds.length === 0}
                              className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
                            >
                              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>
                                {addingParticipants
                                  ? "Añadiendo..."
                                  : `Añadir a la sala (${addParticipantIds.length})`}
                              </span>
                            </button>
                          </>
                        )}
                      </form>
                    )}
                  </div>
                </div>
              )}

              {/* Hilo Editorial */}
              <EditorialChatThread
                activeConv={currentActiveConv}
                visibleMessagesWithSteps={visibleMessagesWithSteps}
                messagesById={messagesById}
                agentsById={agentsById}
                toolExecutionsByRunId={toolExecutionsByRunId}
                activeParticipants={activeParticipants}
                agentSlugs={agentSlugs}
                activeConvInviteApprovals={activeConvInviteApprovals}
                thinkingParticipants={thinkingParticipants}
                collapsedMsgIds={collapsedMsgIds}
                expandedStepRunIds={expandedStepRunIds}
                hasActiveConv={Boolean(currentActiveConv)}
                onToggleCollapse={(msgId) =>
                  setCollapsedMsgIds((prev) => ({ ...prev, [msgId]: !prev[msgId] }))
                }
                onToggleSteps={(runId) =>
                  setExpandedStepRunIds((prev) => ({ ...prev, [runId]: !prev[runId] }))
                }
                onReplyToMessage={handleReplyToMessage}
                onDecideApproval={handleDecision}
                onStopChain={() =>
                  currentActiveConv ? handleStopConversationChain() : handleCancelActiveRuns()
                }
                messagesEndRef={messagesEndRef}
              />

              {/* Composer Unificado */}
              <UnifiedChatComposer
                activeConv={currentActiveConv}
                activeProject={activeProject}
                activeParticipants={activeParticipants}
                providers={providers}
                agentsById={agentsById}
                draftMsg={draftMsg}
                draftSegments={draftSegments}
                replyToMsg={replyToMsg}
                routingHint={routingHint}
                matchingSlashCommands={matchingSlashCommands}
                slashSelectedIdx={slashSelectedIdx}
                quickCommandsCount={quickCommands.length}
                showQuickModels={showQuickModels}
                chatInputRef={chatInputRef}
                chatHighlightRef={chatHighlightRef}
                onDraftChange={setDraftMsg}
                onKeyDown={handleChatInputKeyDown}
                onSubmit={handleSendMessage}
                onApplyQuickCommand={handleApplyQuickCommand}
                onHoverSlashIdx={setSlashSelectedIdx}
                onClearReply={() => setReplyToMsg(null)}
                onOpenQuickCommands={() => setShowQuickCommandsModal(true)}
                onToggleQuickModels={() => {
                  setShowQuickModels((v) => !v);
                  setShowRoomInstructions(false);
                  setShowRoomMemories(false);
                  setShowImportContext(false);
                  setShowAddParticipants(false);
                }}
                onCloseQuickModels={() => setShowQuickModels(false)}
                onAgentUpdated={(updated) =>
                  setAgents((prev) => prev.map((a) => (a.id === updated.id ? updated : a)))
                }
                onError={setError}
                onInsertMention={(token) => {
                  setDraftMsg((prev) => `${prev}${prev ? " " : ""}${token} `);
                  chatInputRef.current?.focus();
                }}
                contextStatus={contextStatus}
                compactingContext={compactingContext}
                onCompactContext={() => void handleCompactContext()}
                attachments={pendingAttachments}
                uploadingAttachment={uploadingAttachment}
                onUploadFiles={(files) => void handleUploadFiles(files)}
                onRemoveAttachment={(path) =>
                  setPendingAttachments((prev) => prev.filter((a) => a.path !== path))
                }
              />
            </main>

            {/* Panel Derecho Colapsable (6 pestañas operativas) */}
            <RightInspectorPanel
              open={rightPanelOpen}
              width={rightPanelWidth}
              onWidthChange={setRightPanelWidth}
              activeTab={rightTab}
              onSelectTab={setRightTab}
              onClose={() => setRightPanelOpen(false)}
              onOpenTabInfo={(tab) => setInfoTabId(tab)}
              activeProject={activeProject}
              activeConv={currentActiveConv}
              agents={agents}
              conversations={conversations}
              approvals={approvals}
              tasks={tasks}
              humanInputTasks={humanInputTasks}
              pendingHumanCount={pendingHumanCount}
              notes={notes}
              visibleNotes={visibleNotes}
              noteFilter={noteFilter}
              onNoteFilterChange={setNoteFilter}
              noteKind={noteKind}
              onNoteKindChange={setNoteKind}
              noteTitle={noteTitle}
              onNoteTitleChange={setNoteTitle}
              noteContent={noteContent}
              onNoteContentChange={setNoteContent}
              onCreateNote={handleCreateNote}
              onDeleteNote={handleDeleteNote}
              newTaskTitle={newTaskTitle}
              onNewTaskTitleChange={setNewTaskTitle}
              onCreateTask={handleCreateTask}
              taskResponses={taskResponses}
              onTaskResponseChange={(taskId, next) =>
                setTaskResponses((prev) => ({ ...prev, [taskId]: next }))
              }
              onRespondTask={handleRespondTask}
              onDecideApproval={handleDecision}
              pendingMemory={pendingMemory}
              activity={activity}
              metrics={metrics}
              onCancelRun={handleCancelRun}
              onRefreshProject={async () => {
                if (activeProject) await loadProjectData(activeProject.id);
              }}
              onError={setError}
            />
          </div>
        )}
      </div>

      {/* Modales y Drawers */}
      <CreateBotModal
        open={showCreateBotModal}
        projectId={activeProjectId}
        agentPresets={agentPresets}
        providers={providers}
        existingAgentCount={agents.length}
        onClose={() => setShowCreateBotModal(false)}
        onCreated={handleBotCreated}
        onError={setError}
      />
      <EditBotAppearanceModal
        agent={editingBot}
        projectId={activeProjectId}
        onClose={() => setEditingBot(null)}
        onSaved={async () => {
          if (activeProjectId) await loadProjectData(activeProjectId);
        }}
        onError={setError}
      />
      <CreateConversationModal
        open={createConvModalMode !== null}
        initialMode={createConvModalMode ?? "group"}
        projectId={activeProjectId}
        agents={agents}
        conversations={conversations}
        onClose={() => setCreateConvModalMode(null)}
        onCreated={handleConversationCreated}
        onError={setError}
      />
      <TabInfoModal tabId={infoTabId} onClose={() => setInfoTabId(null)} />
      <QuickCommandsModal
        open={showQuickCommandsModal}
        projectId={activeProjectId}
        projectName={activeProject?.name}
        commands={quickCommands}
        onCommandsChange={setQuickCommands}
        onSelectCommand={handleApplyQuickCommand}
        onClose={() => setShowQuickCommandsModal(false)}
      />
      <GlobalSearchModal
        open={showGlobalSearch}
        onClose={() => setShowGlobalSearch(false)}
        onSelectResult={handleSelectGlobalSearchResult}
      />
      <ActiveInboxDrawer
        open={showActiveInbox}
        inbox={activeInbox}
        notificationsEnabled={webNotificationsEnabled}
        onToggleNotifications={handleToggleWebNotifications}
        onClose={() => setShowActiveInbox(false)}
        onRefresh={async () => {
          await loadActiveInbox();
          if (activeProjectId) await loadProjectData(activeProjectId);
        }}
        onJumpToProject={(pid, tab) => {
          const proj = projects.find((p) => p.id === pid);
          if (proj && proj.id !== activeProject?.id) setActiveProject(proj);
          if (tab === "settings") {
            setMainView("settings");
          } else if (tab === "pending") {
            setMainView("chat");
            setRightTab("pending");
            setRightPanelOpen(true);
          } else {
            setMainView("chat");
          }
        }}
      />

      <OnboardingWizardModal
        open={showOnboarding}
        status={onboardingStatus}
        onClose={() => setShowOnboarding(false)}
        onDismissForNow={() => {
          if (typeof window !== "undefined") {
            window.localStorage.setItem("mb_ade_onboarding_dismissed", "1");
          }
          setShowOnboarding(false);
        }}
        onCompleted={async (result: OnboardingBootstrapResult) => {
          if (typeof window !== "undefined") {
            window.localStorage.removeItem("mb_ade_onboarding_dismissed");
          }
          setShowOnboarding(false);
          const updatedProjects = await apiFetch<Project[]>("/api/v1/projects");
          setProjects(updatedProjects);
          const createdProject = updatedProjects.find((p) => p.id === result.project_id) ?? null;
          if (createdProject) {
            setActiveProject(createdProject);
            const convList = await apiFetch<Conversation[]>(
              `/api/v1/projects/${createdProject.id}/conversations`
            );
            setConversations(convList);
            const createdConv =
              convList.find((c) => c.id === result.conversation_id) ?? convList[0] ?? null;
            setActiveConv(createdConv);
          }
          setMainView("chat");
          void loadOnboardingStatus();
        }}
      />
    </div>
  );
}
