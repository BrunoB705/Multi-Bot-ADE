"use client";

import {
  Activity,
  AlertTriangle,
  Bell,
  Brain,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Cpu,
  Import,
  Info,
  LayoutGrid,
  Lock,
  MessageSquare,
  Mic,
  Pencil,
  Plus,
  Reply,
  Search,
  Send,
  Settings,
  Slash,
  Sparkles,
  StopCircle,
  Trash2,
  UserPlus,
  X,
} from "lucide-react";
import Link from "next/link";
import { FormEvent, KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ActiveInboxDrawer } from "@/components/ActiveInboxDrawer";
import { GlobalSearchModal } from "@/components/GlobalSearchModal";
import { QuickAgentModelsBar } from "@/components/QuickAgentModelsBar";
import { QuickCommandsModal } from "@/components/QuickCommandsModal";
import { TabInfoModal, WorkspaceTabId } from "@/components/TabInfoModal";
import { useDialog } from "@/components/ThemedDialog";
import { ThemeToggle } from "@/components/ThemeToggle";
import { getAgentColor } from "@/lib/agentColors";
import { parseMentionSegments } from "@/lib/mentions";
import {
  expandQuickCommand,
  loadQuickCommands,
  QuickCommand,
} from "@/lib/quickCommands";
import {
  ActiveInboxData,
  ActivityRunSummary,
  AgentMemoryItem,
  AgentPresetItem,
  AgentProfile,
  API_URL,
  apiFetch,
  APP_DISPLAY_NAME,
  ApprovalItem,
  BoardNoteItem,
  ChatMessage,
  Conversation,
  ConversationMemoryItem,
  GlobalSearchResult,
  PostMessageResult,
  Project,
  ProjectMetrics,
  ProviderItem,
  ProviderModelItem,
  TaskItem,
} from "@/lib/api";

import { ChatMarkdown } from "@/components/ChatMarkdown";
import { ActivityPanel } from "@/features/activity/ActivityPanel";
import { AgentMemoryPanel } from "@/features/memory/AgentMemoryPanel";
import { SettingsPanel } from "@/features/settings/SettingsPanel";
import { RoutinesPanel, VoiceCallPanel } from "@/features/voice/VoiceAndRoutinesPanels";

type WorkspaceTab = WorkspaceTabId;

const STATUS_BADGE: Record<string, string> = {
  idle: "bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-500/35",
  thinking: "bg-indigo-50 text-indigo-800 border-indigo-200 dark:bg-sky-500/15 dark:text-sky-300 dark:border-sky-500/35",
  working: "bg-cyan-50 text-cyan-800 border-cyan-200 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-500/35",
  awaiting_approval: "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:border-amber-500/35",
  waiting_for_input: "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:border-amber-500/35",
  in_call: "bg-purple-50 text-purple-800 border-purple-200 dark:bg-purple-500/15 dark:text-purple-300 dark:border-purple-500/35",
  failed: "bg-red-50 text-red-800 border-red-200 dark:bg-red-500/15 dark:text-red-300 dark:border-red-500/35",
  disabled: "bg-elevated text-muted border-border-subtle",
};

const NOTE_KIND_BADGE: Record<string, string> = {
  finding: "bg-indigo-50 text-indigo-800 border-indigo-200 dark:bg-sky-500/15 dark:text-sky-300 dark:border-sky-500/35",
  decision: "bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-500/35",
  blocker: "bg-red-50 text-red-800 border-red-200 dark:bg-red-500/15 dark:text-red-300 dark:border-red-500/35",
  progress: "bg-cyan-50 text-cyan-800 border-cyan-200 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-500/35",
};

const inputBase =
  "rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export default function WorkspacePage() {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("chat");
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
  const [routingHint, setRoutingHint] = useState<string | null>(null);
  const [newProjectName, setNewProjectName] = useState("");
  const [newAgentSlug, setNewAgentSlug] = useState("");
  const [newAgentName, setNewAgentName] = useState("");
  const [newAgentDescription, setNewAgentDescription] = useState("");
  const [newAgentInstructions, setNewAgentInstructions] = useState("");
  const [selectedPresetSlug, setSelectedPresetSlug] = useState("");
  const [agentPresets, setAgentPresets] = useState<AgentPresetItem[]>([]);
  const [newAgentProviderId, setNewAgentProviderId] = useState("");
  const [newAgentModelId, setNewAgentModelId] = useState("");
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [sidebarModels, setSidebarModels] = useState<ProviderModelItem[]>([]);
  const [sendOpencodeSession, setSendOpencodeSession] = useState(true);

  const [showDirectForm, setShowDirectForm] = useState(false);
  const [showGroupForm, setShowGroupForm] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [groupInstructions, setGroupInstructions] = useState("");
  const [groupChatMode, setGroupChatMode] = useState<"natural" | "guided_debate">("natural");
  const [groupAgentIds, setGroupAgentIds] = useState<string[]>([]);
  const [groupCoordinatorId, setGroupCoordinatorId] = useState("");
  const [groupAllowAgentToAgent, setGroupAllowAgentToAgent] = useState(true);
  const [groupMaxAgentHops, setGroupMaxAgentHops] = useState(6);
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
  const [groupSourceConvId, setGroupSourceConvId] = useState("");
  const [showImportContext, setShowImportContext] = useState(false);
  const [importSourceConvId, setImportSourceConvId] = useState("");
  const [importingContext, setImportingContext] = useState(false);

  const [showGlobalSearch, setShowGlobalSearch] = useState(false);
  const [showActiveInbox, setShowActiveInbox] = useState(false);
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

  useEffect(() => {
    if (activeTab !== "chat") return;
    messagesEndRef.current?.scrollIntoView({ behavior: "auto" });
  }, [activeTab, messages.length, activeConv?.id]);

  const agentsById = Object.fromEntries(agents.map((a) => [a.id, a]));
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

  const triggerWebNotification = useCallback(
    (title: string, body: string) => {
      if (
        !webNotificationsEnabled ||
        typeof window === "undefined" ||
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

  useEffect(() => {
    void loadProjects();
    void loadActiveInbox();
  }, [loadProjects, loadActiveInbox]);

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
    setGroupAgentIds([]);
    setGroupCoordinatorId("");
    setShowGroupForm(false);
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
    es.addEventListener("tool_call_completed", scheduleActivityRefresh);
    es.addEventListener("run_completed", scheduleChatRefresh);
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
    es.addEventListener("input_requested", () => {
      scheduleApprovalsRefresh();
      void loadActiveInbox();
      triggerWebNotification(
        "Un agente necesita tu respuesta",
        "Abrí la Bandeja Activa para destrabar el agente."
      );
    });
    es.addEventListener("approval_requested", () => {
      scheduleApprovalsRefresh();
      void loadActiveInbox();
      triggerWebNotification(
        "Aprobación pendiente",
        "Un agente solicitó tu confirmación en Multi-Bot ADE."
      );
    });
    es.addEventListener("approval_decided", () => {
      scheduleApprovalsRefresh();
      void loadActiveInbox();
    });
    es.addEventListener("worktree_summary_ready", () => {
      void loadActiveInbox();
      triggerWebNotification(
        "Cambios listos en Git Worktree",
        "Un agente terminó de modificar código y generó el resumen."
      );
    });
    es.addEventListener("memory_proposed", () => void refreshPendingMemory(activeProjectId));
    es.addEventListener("conversation_compacted", () => {
      void refreshConversations(activeProjectId);
      if (activeConvIdRef.current) {
        void loadRoomMemories(activeProjectId, activeConvIdRef.current);
      }
    });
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

  async function handleCreateProject(e: FormEvent) {
    e.preventDefault();
    if (!newProjectName.trim()) return;
    setError(null);
    try {
      const created = await apiFetch<Project>("/api/v1/projects", {
        method: "POST",
        body: JSON.stringify({ name: newProjectName.trim() }),
      });
      setNewProjectName("");
      setProjects((prev) => [created, ...prev]);
      setActiveProject(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el proyecto");
    }
  }

  function handleSelectAgentPreset(slug: string) {
    setSelectedPresetSlug(slug);
    if (!slug) {
      setNewAgentDescription("");
      setNewAgentInstructions("");
      return;
    }
    const preset = agentPresets.find((p) => p.slug === slug);
    if (!preset) return;
    setNewAgentSlug(preset.slug);
    setNewAgentName(preset.name);
    setNewAgentDescription(preset.description);
    setNewAgentInstructions(preset.system_instructions);
  }

  async function handleCreateAgent(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !newAgentSlug.trim() || !newAgentName.trim()) return;
    setError(null);
    try {
      const created = await apiFetch<AgentProfile>(
        `/api/v1/projects/${activeProject.id}/agents`,
        {
          method: "POST",
          body: JSON.stringify({
            slug: newAgentSlug.trim().toLowerCase(),
            name: newAgentName.trim(),
            description: newAgentDescription.trim(),
            system_instructions: newAgentInstructions,
            provider_connection_id: newAgentProviderId || null,
            model_id: newAgentModelId.trim() || "mock-default",
            config_json: { send_opencode_session: sendOpencodeSession },
            grant_default_tools: true,
          }),
        }
      );
      setNewAgentSlug("");
      setNewAgentName("");
      setNewAgentDescription("");
      setNewAgentInstructions("");
      setSelectedPresetSlug("");
      setAgents((prev) => [...prev, created]);

      await createDirectConversation(activeProject.id, created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el agente");
    }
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
    setActiveTab("chat");
    return conv;
  }

  async function handleCreateDirectConversation(agent: AgentProfile) {
    if (!activeProject) return;
    setError(null);
    try {
      await createDirectConversation(activeProject.id, agent);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear el chat 1:1");
    }
  }

  function toggleGroupAgent(agentId: string) {
    setGroupAgentIds((prev) =>
      prev.includes(agentId) ? prev.filter((id) => id !== agentId) : [...prev, agentId]
    );
  }

  async function handleCreateGroupConversation(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !groupTitle.trim() || groupAgentIds.length < 2) return;
    setError(null);
    try {
      const conv = await apiFetch<Conversation>(
        `/api/v1/projects/${activeProject.id}/conversations`,
        {
          method: "POST",
          body: JSON.stringify({
            type: "group",
            title: groupTitle.trim(),
            instructions: groupInstructions.trim(),
            chat_mode: groupChatMode,
            agent_ids: groupAgentIds,
            coordinator_agent_id: groupCoordinatorId || null,
            allow_agent_to_agent: groupAllowAgentToAgent,
            max_agent_hops: groupMaxAgentHops,
            source_conversation_id: groupSourceConvId || null,
          }),
        }
      );
      setGroupTitle("");
      setGroupInstructions("");
      setGroupChatMode("natural");
      setGroupSourceConvId("");
      setGroupAgentIds([]);
      setGroupCoordinatorId("");
      setGroupAllowAgentToAgent(true);
      setGroupMaxAgentHops(6);
      setShowGroupForm(false);
      setConversations((prev) => [conv, ...prev]);
      setActiveConv(conv);
      setActiveTab("chat");
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo crear la sala grupal");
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
      setActiveTab("board");
    } else if (result.kind === "worktree") {
      setActiveTab("settings");
    } else if (result.conversation_id) {
      setActiveTab("chat");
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

  async function handleSendMessage(e: FormEvent) {
    e.preventDefault();
    if (!activeProject || !activeConv || !draftMsg.trim()) return;
    setError(null);
    const content = draftMsg.trim();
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
      created_at: new Date().toISOString(),
    };
    setDraftMsg("");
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

  async function handleRenameAgent(agent: AgentProfile) {
    if (!activeProject) return;
    const raw = await prompt({
      title: "Renombrar agente",
      message: `Ingresá el nuevo nombre para @${agent.slug}:`,
      defaultValue: agent.name,
      confirmLabel: "Guardar",
    });
    const nextName = raw?.trim();
    if (!nextName || nextName === agent.name) return;
    setError(null);
    try {
      await apiFetch(`/api/v1/projects/${activeProject.id}/agents/${agent.id}`, {
        method: "PATCH",
        body: JSON.stringify({ name: nextName }),
      });
      await loadProjectData(activeProject.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo renombrar el agente");
    }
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

  const tabs = [
    { id: "chat", label: "Chat", infoName: "Chat", icon: MessageSquare },
    {
      id: "pending",
      label: `Pending & Tasks (${pendingHumanCount})`,
      infoName: "Pending & Tasks",
      icon: AlertTriangle,
    },
    { id: "board", label: `Board (${notes.length})`, infoName: "Board", icon: LayoutGrid },
    {
      id: "memory",
      label: pendingMemory.length > 0 ? `Memory (${pendingMemory.length})` : "Memory",
      infoName: "Memory",
      icon: Brain,
    },
    {
      id: "activity",
      label: `Activity & Metrics (${activity.length})`,
      infoName: "Activity & Metrics",
      icon: Activity,
    },
    { id: "voice", label: "Voice", infoName: "Voice", icon: Mic },
    { id: "routines", label: "Routines", infoName: "Routines", icon: Clock },
    { id: "settings", label: "Settings", infoName: "Settings", icon: Settings },
  ] as const;

  return (
    <div className="h-screen overflow-hidden grid grid-cols-1 lg:grid-cols-12 bg-canvas text-foreground">
      {/* Sidebar Izquierda (Minimal Chrome) */}
      <aside className="lg:col-span-3 min-h-0 border-b lg:border-b-0 lg:border-r border-border-subtle bg-surface p-4 flex flex-col gap-5 overflow-y-auto">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-accent/10 text-accent">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </span>
            <span className="font-semibold text-sm tracking-tight text-foreground">
              {APP_DISPLAY_NAME}
            </span>
          </div>
          <Link
            href="/login"
            className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline"
          >
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Auth</span>
          </Link>
        </div>

        {error && (
          <div
            role="alert"
            className="rounded-xl border border-danger/30 bg-red-50 dark:bg-red-500/10 p-2.5 text-xs font-medium text-red-700 dark:text-red-300"
          >
            {error}
          </div>
        )}

        <section className="space-y-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-muted">
            Proyectos
          </h2>
          <form onSubmit={handleCreateProject} className="flex gap-1.5">
            <input
              aria-label="Nombre del nuevo proyecto"
              value={newProjectName}
              onChange={(e) => setNewProjectName(e.target.value)}
              placeholder="Nuevo proyecto..."
              className={`flex-1 ${inputBase}`}
            />
            <button
              type="submit"
              aria-label="Crear proyecto"
              className="inline-flex items-center justify-center rounded-xl bg-accent px-2.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
            </button>
          </form>
          <ul className="space-y-1">
            {projects.map((p) => (
              <li key={p.id} className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => {
                    setActiveProject(p);
                    setActiveConv(null);
                  }}
                  className={`flex-1 min-w-0 truncate text-left rounded-xl px-3 py-2 text-xs transition-colors cursor-pointer ${
                    activeProject?.id === p.id
                      ? "bg-indigo-50 dark:bg-elevated text-accent font-semibold border border-indigo-200 dark:border-border-subtle"
                      : "text-secondary hover:bg-elevated"
                  }`}
                >
                  {p.name}
                </button>
                <button
                  type="button"
                  aria-label={`Renombrar proyecto ${p.name}`}
                  onClick={() => void handleRenameProject(p)}
                  className="rounded-lg p-1.5 text-muted hover:text-accent hover:bg-indigo-50 dark:hover:bg-elevated transition-colors cursor-pointer shrink-0"
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label={`Eliminar proyecto ${p.name}`}
                  onClick={() => void handleDeleteProject(p)}
                  className="rounded-lg p-1.5 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer shrink-0"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        </section>

        {activeProject && (
          <section className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-muted">
                Conversaciones ({conversations.length})
              </h2>
              {agents.length >= 1 && (
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    onClick={() => {
                      setShowDirectForm((v) => !v);
                      setShowGroupForm(false);
                    }}
                    className="text-xs font-medium text-accent hover:underline cursor-pointer"
                  >
                    {showDirectForm ? "Cerrar" : "+ Chat 1:1"}
                  </button>
                  {agents.length >= 2 && (
                    <button
                      type="button"
                      onClick={() => {
                        setShowGroupForm((v) => !v);
                        setShowDirectForm(false);
                      }}
                      className="text-xs font-medium text-accent hover:underline cursor-pointer"
                    >
                      {showGroupForm ? "Cerrar" : "+ Sala grupal"}
                    </button>
                  )}
                </div>
              )}
            </div>

            {showDirectForm && (
              <div className="rounded-xl border border-border-subtle bg-elevated p-3 space-y-2">
                <p className="text-xs text-muted">Elegí un agente para iniciar chat 1:1:</p>
                <div className="space-y-1">
                  {agents.map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      onClick={() => {
                        setShowDirectForm(false);
                        void handleCreateDirectConversation(a);
                      }}
                      className="w-full text-left rounded-lg border border-border-subtle bg-surface px-2.5 py-1.5 text-xs text-foreground hover:bg-indigo-50 dark:hover:bg-canvas transition-colors cursor-pointer flex items-center justify-between gap-2"
                    >
                      <span className="truncate font-medium">{a.name}</span>
                      <span className="font-mono text-muted shrink-0">@{a.slug}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {showGroupForm && (
              <form
                onSubmit={handleCreateGroupConversation}
                className="rounded-xl border border-border-subtle bg-elevated p-3 space-y-2.5"
              >
                <input
                  aria-label="Nombre de la sala grupal"
                  value={groupTitle}
                  onChange={(e) => setGroupTitle(e.target.value)}
                  placeholder="Nombre de la sala grupal..."
                  className={`w-full ${inputBase}`}
                />
                <textarea
                  aria-label="Instrucciones o propósito de la sala"
                  value={groupInstructions}
                  onChange={(e) => setGroupInstructions(e.target.value)}
                  rows={2}
                  placeholder="Propósito / instrucciones de la sala (opcional)..."
                  className={`w-full ${inputBase}`}
                />
                <select
                  aria-label="Modo de dinámica grupal"
                  value={groupChatMode}
                  onChange={(e) =>
                    setGroupChatMode(e.target.value as "natural" | "guided_debate")
                  }
                  className={`w-full ${inputBase}`}
                >
                  <option value="natural">Modo: Equipo natural (rápido, sin eco)</option>
                  <option value="guided_debate">Modo: Debate guiado (Turn Director)</option>
                </select>
                <div className="space-y-1.5">
                  <p className="text-xs text-muted">Participantes (mín. 2):</p>
                  {agents.map((a) => (
                    <label
                      key={a.id}
                      className="flex items-center gap-2 text-xs text-secondary cursor-pointer"
                    >
                      <input
                        type="checkbox"
                        checked={groupAgentIds.includes(a.id)}
                        onChange={() => toggleGroupAgent(a.id)}
                      />
                      <span>
                        {a.name} (@{a.slug})
                      </span>
                    </label>
                  ))}
                </div>
                <select
                  aria-label="Coordinador de sala grupal"
                  value={groupCoordinatorId}
                  onChange={(e) => setGroupCoordinatorId(e.target.value)}
                  className={`w-full ${inputBase}`}
                >
                  <option value="">Sin coordinador (router rápido / @menciones)</option>
                  {groupAgentIds.map((id) => {
                    const a = agentsById[id];
                    return a ? (
                      <option key={id} value={id}>
                        Coordinador: @{a.slug}
                      </option>
                    ) : null;
                  })}
                </select>
                <label className="flex items-center gap-2 text-xs text-secondary cursor-pointer">
                  <input
                    type="checkbox"
                    checked={groupAllowAgentToAgent}
                    onChange={(e) => setGroupAllowAgentToAgent(e.target.checked)}
                  />
                  <span>Permitir diálogo entre agentes</span>
                </label>
                {groupAllowAgentToAgent && (
                  <select
                    aria-label="Máximo de turnos entre agentes"
                    value={groupMaxAgentHops}
                    onChange={(e) => setGroupMaxAgentHops(Number(e.target.value))}
                    className={`w-full ${inputBase}`}
                  >
                    {[4, 6, 8, 12, 16, 24].map((n) => (
                      <option key={n} value={n}>
                        Techo de charla: máx. {n} turnos
                      </option>
                    ))}
                  </select>
                )}
                <select
                  aria-label="Traer contexto de otra sala (opcional)"
                  value={groupSourceConvId}
                  onChange={(e) => setGroupSourceConvId(e.target.value)}
                  className={`w-full ${inputBase}`}
                >
                  <option value="">Sin contexto importado de otra sala</option>
                  {conversations.map((c) => (
                    <option key={c.id} value={c.id}>
                      Traer resumen de: {c.title}
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  disabled={groupAgentIds.length < 2 || !groupTitle.trim()}
                  className="w-full rounded-xl bg-accent py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
                >
                  Crear sala grupal
                </button>
              </form>
            )}

            <ul className="space-y-1">
              {conversations.map((c) => (
                <li key={c.id} className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => {
                      setActiveConv(c);
                      setActiveTab("chat");
                    }}
                    className={`flex-1 min-w-0 text-left rounded-xl px-3 py-2 text-xs flex items-center justify-between transition-colors cursor-pointer ${
                      activeConv?.id === c.id && activeTab === "chat"
                        ? "bg-indigo-50 dark:bg-elevated text-accent font-semibold border border-indigo-200 dark:border-border-subtle"
                        : "text-secondary hover:bg-elevated"
                    }`}
                  >
                    <span className="truncate">{c.title}</span>
                    <span className="ml-2 rounded-md bg-surface border border-border-subtle px-1.5 py-0.5 font-mono text-xs text-muted shrink-0">
                      {c.type === "group" ? "Grupal" : "1:1"}
                    </span>
                  </button>
                  <button
                    type="button"
                    aria-label={`Renombrar conversación ${c.title}`}
                    onClick={() => void handleRenameConversation(c)}
                    className="rounded-lg p-1.5 text-muted hover:text-accent hover:bg-indigo-50 dark:hover:bg-elevated transition-colors cursor-pointer shrink-0"
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label={`Eliminar conversación ${c.title}`}
                    onClick={() => void handleDeleteConversation(c)}
                    className="rounded-lg p-1.5 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer shrink-0"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {activeProject && (
          <section className="space-y-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-muted">
              Agentes ({agents.length})
            </h2>
            <form onSubmit={handleCreateAgent} className="space-y-1.5">
              {agentPresets.length > 0 && (
                <select
                  aria-label="Plantilla predeterminada de agente (SKILL.md)"
                  value={selectedPresetSlug}
                  onChange={(e) => handleSelectAgentPreset(e.target.value)}
                  className={`w-full ${inputBase}`}
                >
                  <option value="">Plantilla (SKILL.md): Personalizado</option>
                  {agentPresets.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      @{p.slug} — {p.name}
                    </option>
                  ))}
                </select>
              )}
              <input
                aria-label="Slug del agente"
                value={newAgentSlug}
                onChange={(e) => setNewAgentSlug(e.target.value)}
                placeholder="slug (ej: investigador)"
                className={`w-full ${inputBase}`}
              />
              <div className="flex gap-1.5">
                <input
                  aria-label="Nombre visible del agente"
                  value={newAgentName}
                  onChange={(e) => setNewAgentName(e.target.value)}
                  placeholder="Nombre visible"
                  className={`flex-1 ${inputBase}`}
                />
                <button
                  type="submit"
                  className="rounded-xl border border-border-strong bg-elevated px-3 py-2 text-xs font-medium text-foreground hover:bg-canvas transition-colors cursor-pointer"
                >
                  Crear
                </button>
              </div>
              {selectedPresetSlug && (
                <div className="space-y-1 rounded-xl border border-border-subtle bg-elevated/70 p-2">
                  <p className="text-[11px] font-medium text-muted">
                    Instrucciones cargadas desde{" "}
                    <span className="font-mono text-accent">
                      {agentPresets.find((p) => p.slug === selectedPresetSlug)?.skill_filename}
                    </span>{" "}
                    (editables):
                  </p>
                  <textarea
                    aria-label="Instrucciones iniciales del agente"
                    value={newAgentInstructions}
                    onChange={(e) => setNewAgentInstructions(e.target.value)}
                    rows={3}
                    className={`w-full ${inputBase}`}
                  />
                </div>
              )}
              {providers.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  <select
                    aria-label="Proveedor para nuevo agente"
                    value={newAgentProviderId}
                    onChange={(e) => {
                      const pid = e.target.value;
                      setNewAgentProviderId(pid);
                      if (!pid || !activeProject) {
                        setSidebarModels([]);
                        return;
                      }
                      void apiFetch<ProviderModelItem[]>(
                        `/api/v1/projects/${activeProject.id}/providers/${pid}/models`
                      )
                        .then((list) => {
                          setSidebarModels(list);
                          if (list[0]) setNewAgentModelId(list[0].id);
                        })
                        .catch(() => setSidebarModels([]));
                    }}
                    className={`w-full ${inputBase}`}
                  >
                    <option value="">Proveedor: Mock local</option>
                    {providers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.provider_type})
                      </option>
                    ))}
                  </select>
                  {sidebarModels.length > 0 ? (
                    <select
                      aria-label="Modelo para nuevo agente"
                      value={newAgentModelId}
                      onChange={(e) => setNewAgentModelId(e.target.value)}
                      className={`w-full ${inputBase}`}
                    >
                      {sidebarModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.id}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      aria-label="Model ID para nuevo agente"
                      value={newAgentModelId}
                      onChange={(e) => setNewAgentModelId(e.target.value)}
                      placeholder="model_id (ej: deepseek-v4.1-flash)"
                      className={`w-full ${inputBase}`}
                    />
                  )}
                </div>
              )}
              <label className="flex items-center gap-2 text-xs text-muted cursor-pointer pt-1">
                <input
                  type="checkbox"
                  checked={sendOpencodeSession}
                  onChange={(e) => setSendOpencodeSession(e.target.checked)}
                />
                <span>Enviar header x-opencode-session</span>
              </label>
            </form>
            <ul className="space-y-1.5">
              {agents.map((a) => {
                const agentColor = getAgentColor(a.slug || a.id);
                return (
                  <li
                    key={a.id}
                    className={`rounded-xl border border-border-subtle border-l-4 ${agentColor.borderLeft} bg-elevated p-2.5 flex items-center justify-between gap-2`}
                  >
                    <div className="min-w-0">
                      <p className="flex items-center gap-1.5 text-xs font-medium text-foreground truncate">
                        <span
                          className={`inline-block h-2 w-2 rounded-full shrink-0 ${agentColor.dot}`}
                          aria-hidden="true"
                        />
                        <span className="truncate">{a.name}</span>
                      </p>
                      <p className={`font-mono text-xs truncate ${agentColor.text}`}>@{a.slug}</p>
                    </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <span
                      className={`rounded-full border px-2.5 py-0.5 font-mono text-xs font-medium ${
                        STATUS_BADGE[a.observable_status] || STATUS_BADGE.idle
                      }`}
                    >
                      {a.observable_status}
                    </span>
                    <button
                      type="button"
                      aria-label={`Nuevo chat 1:1 con ${a.name}`}
                      title="Nuevo chat 1:1"
                      onClick={() => void handleCreateDirectConversation(a)}
                      className="rounded-lg p-1.5 text-muted hover:text-accent hover:bg-indigo-50 dark:hover:bg-elevated transition-colors cursor-pointer"
                    >
                      <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Renombrar agente ${a.name}`}
                      onClick={() => void handleRenameAgent(a)}
                      className="rounded-lg p-1.5 text-muted hover:text-accent hover:bg-indigo-50 dark:hover:bg-elevated transition-colors cursor-pointer"
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Eliminar agente ${a.name}`}
                      onClick={() => void handleDeleteAgent(a)}
                      className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </li>
                );
              })}
            </ul>
          </section>
        )}
      </aside>

      {/* Área Principal con Pestañas Operativas */}
      <main className="lg:col-span-9 flex flex-col min-w-0 min-h-0 overflow-hidden">
        <header className="shrink-0 border-b border-border-subtle bg-surface px-4 sm:px-5 py-3 flex flex-wrap items-center justify-between gap-3">
          <nav
            role="tablist"
            aria-label="Secciones del workspace"
            className="flex items-center gap-1.5 overflow-x-auto max-w-full pb-1 sm:pb-0"
          >
            {tabs.map((tab) => {
              const Icon = tab.icon;
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => setActiveTab(tab.id)}
                  className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-xl px-3 py-2 text-xs font-medium transition-colors cursor-pointer ${
                    selected
                      ? "bg-accent text-accent-foreground font-semibold shadow-xs"
                      : "text-secondary hover:bg-elevated"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </nav>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setShowGlobalSearch(true)}
              title="Búsqueda global (Ctrl+K)"
              className="inline-flex items-center gap-1.5 rounded-xl border border-border-subtle bg-elevated px-2.5 py-1.5 text-xs text-secondary hover:text-foreground hover:border-border-strong transition-colors cursor-pointer"
            >
              <Search className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Buscar</span>
              <kbd className="hidden md:inline rounded border border-border-strong bg-surface px-1 font-mono text-[10px] text-muted">
                Ctrl+K
              </kbd>
            </button>
            <button
              type="button"
              onClick={() => {
                void loadActiveInbox();
                setShowActiveInbox(true);
              }}
              aria-label="Abrir bandeja activa"
              title="Bandeja activa global"
              className="relative inline-flex items-center gap-1.5 rounded-xl border border-border-subtle bg-elevated px-2.5 py-1.5 text-xs font-medium text-secondary hover:text-foreground hover:border-border-strong transition-colors cursor-pointer"
            >
              <Bell className="h-3.5 w-3.5" aria-hidden="true" />
              {(activeInbox?.total_pending ?? 0) > 0 && (
                <span className="rounded-full bg-amber-500 px-1.5 py-0.25 font-mono text-[10px] font-bold text-white">
                  {activeInbox?.total_pending}
                </span>
              )}
            </button>
            {activeProject && (
              <span className="hidden xl:inline text-xs text-muted">
                Proyecto: <strong className="text-foreground">{activeProject.name}</strong>
              </span>
            )}
            <ThemeToggle />
          </div>
        </header>

        <div className="relative flex-1 min-h-0 flex flex-col overflow-hidden">
          <button
            type="button"
            aria-label={`Información sobre ${
              tabs.find((t) => t.id === activeTab)?.infoName ?? "esta sección"
            }`}
            title={`Información sobre ${
              tabs.find((t) => t.id === activeTab)?.infoName ?? "esta sección"
            }`}
            onClick={() => setInfoTabId(activeTab)}
            className="absolute top-3 left-3 z-20 inline-flex h-7 w-7 items-center justify-center rounded-full border border-border-subtle bg-surface/90 text-muted shadow-xs hover:text-accent hover:border-accent/50 transition-colors cursor-pointer"
          >
            <Info className="h-3.5 w-3.5" aria-hidden="true" />
          </button>

        {/* TAB 1: CHAT (Caja centrada con scroll interno fijo) */}
        {activeTab === "chat" && (
          <div className="flex-1 min-h-0 flex flex-col px-2 sm:px-4 py-3 sm:py-4 overflow-hidden">
            <div className="max-w-6xl w-full mx-auto flex-1 min-h-0 flex flex-col rounded-2xl border border-border-subtle bg-surface shadow-xs overflow-hidden">
              <div className="shrink-0 border-b border-border-subtle bg-elevated/70 px-4 sm:px-6 py-2.5 text-xs text-muted">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    {activeConv
                      ? activeConv.type === "group"
                        ? `${activeConv.title} · Sala grupal (${activeParticipants
                            .map((a) => `@${a.slug}`)
                            .join(", ")})`
                        : `${activeConv.title} · Chat directo 1:1`
                      : "Seleccioná o creá una conversación"}
                  </span>
                  {currentActiveConv && (
                    <div className="flex flex-wrap items-center gap-2 shrink-0">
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
                            className="rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs text-secondary focus:outline-none focus:ring-2 focus:ring-accent/30"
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
                            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 ${
                              currentActiveConv.allow_agent_to_agent
                                ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/45 dark:bg-emerald-500/15 dark:text-emerald-300"
                                : "border-border-strong bg-surface text-secondary hover:bg-canvas"
                            }`}
                          >
                            <span
                              className={`inline-block h-1.5 w-1.5 rounded-full ${
                                currentActiveConv.allow_agent_to_agent ? "bg-emerald-500" : "bg-muted"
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
                              className="rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs text-secondary focus:outline-none focus:ring-2 focus:ring-accent/30"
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
                          className="inline-flex items-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/45 dark:bg-red-500/15 px-2.5 py-1 text-xs font-semibold text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/25 transition-colors cursor-pointer disabled:opacity-50"
                        >
                          <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{stoppingChain ? "Deteniendo..." : "Detener charla"}</span>
                        </button>
                      )}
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
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer shrink-0 ${
                          showQuickModels
                            ? "border-accent/50 bg-accent/10 text-accent"
                            : "border-border-strong bg-surface text-secondary hover:bg-canvas"
                        }`}
                      >
                        <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Modelos</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setDraftRoomInstructions(currentActiveConv.instructions ?? "");
                          setShowRoomInstructions((v) => !v);
                          setShowQuickModels(false);
                          setShowRoomMemories(false);
                          setShowAddParticipants(false);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer shrink-0 ${
                          showRoomInstructions || currentActiveConv.instructions
                            ? "border-accent/50 bg-accent/10 text-accent"
                            : "border-border-strong bg-surface text-secondary hover:bg-canvas"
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
                          setShowAddParticipants(false);
                        }}
                        className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer shrink-0 ${
                          showRoomMemories || roomMemories.length > 0
                            ? "border-indigo-300 bg-indigo-50 text-indigo-800 dark:border-sky-500/45 dark:bg-sky-500/15 dark:text-sky-300"
                            : "border-border-strong bg-surface text-secondary hover:bg-canvas"
                        }`}
                      >
                        <Brain className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Memorias ({roomMemories.length})</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setShowImportContext((v) => !v);
                          setShowRoomMemories(false);
                          setShowRoomInstructions(false);
                          setShowAddParticipants(false);
                        }}
                        title="Importar resumen y memorias de otra sala"
                        className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-xs font-medium text-secondary hover:bg-canvas transition-colors cursor-pointer shrink-0"
                      >
                        <Import className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Importar contexto</span>
                      </button>
                      {currentActiveConv.type === "group" && (
                        <button
                          type="button"
                          onClick={() => {
                            setShowAddParticipants((v) => !v);
                            setShowRoomMemories(false);
                            setShowRoomInstructions(false);
                            setAddParticipantIds([]);
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-xs font-medium text-accent hover:bg-canvas transition-colors cursor-pointer shrink-0"
                        >
                          <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{showAddParticipants ? "Cerrar" : "Añadir agente"}</span>
                        </button>
                      )}
                    </div>
                  )}
                </div>

                {currentActiveConv && activeProject && showQuickModels && (
                  <QuickAgentModelsBar
                    projectId={activeProject.id}
                    participants={activeParticipants}
                    providers={providers}
                    onAgentUpdated={(updated) =>
                      setAgents((prev) => prev.map((a) => (a.id === updated.id ? updated : a)))
                    }
                    onClose={() => setShowQuickModels(false)}
                    onError={setError}
                  />
                )}

                {currentActiveConv && showImportContext && (
                  <form
                    onSubmit={handleImportContextFromRoom}
                    className="mt-2.5 pt-2.5 border-t border-border-subtle flex flex-wrap items-center gap-2"
                  >
                    <select
                      aria-label="Sala origen para importar contexto"
                      value={importSourceConvId}
                      onChange={(e) => setImportSourceConvId(e.target.value)}
                      className={`flex-1 min-w-[200px] ${inputBase}`}
                    >
                      <option value="">Elegí otra sala para traer su resumen y memorias...</option>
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

                {currentActiveConv && showRoomInstructions && (
                  <form
                    onSubmit={handleSaveRoomInstructions}
                    className="mt-2.5 pt-2.5 border-t border-border-subtle space-y-2"
                  >
                    <p className="text-xs font-medium text-secondary">
                      Propósito e instrucciones compartidas de esta sala (se inyectan en el contexto dinámico):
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

                {currentActiveConv && showRoomMemories && (
                  <div className="mt-2.5 pt-2.5 border-t border-border-subtle space-y-2.5">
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
                        Aún no hay memorias en esta sala. Los agentes también pueden guardar decisiones con{" "}
                        <code className="font-mono">conversation.remember</code>.
                      </p>
                    ) : (
                      <ul className="space-y-1.5 max-h-44 overflow-y-auto">
                        {roomMemories.map((mem) => {
                          const authorAgent = mem.author_id ? agentsById[mem.author_id] : null;
                          return (
                            <li
                              key={mem.id}
                              className="flex items-start justify-between gap-2 rounded-xl border border-border-subtle bg-surface px-3 py-2 text-xs"
                            >
                              <div className="min-w-0 space-y-0.5">
                                <p className="text-foreground whitespace-pre-wrap">{mem.content}</p>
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

                {activeConv?.type === "group" && showAddParticipants && (
                  <form
                    onSubmit={handleAddGroupParticipants}
                    className="mt-2.5 pt-2.5 border-t border-border-subtle space-y-2"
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

              <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-6 space-y-4 bg-canvas/40">
                {visibleMessagesWithSteps.map(({ message: m, steps }) => {
                  if (m.sender_type === "system") {
                    return (
                      <div
                        key={m.id}
                        role="status"
                        className="mx-auto max-w-[90%] sm:max-w-[75%] rounded-xl border border-amber-300/80 bg-amber-50/80 dark:border-amber-500/35 dark:bg-amber-500/10 px-3.5 py-2 text-center text-xs text-amber-900 dark:text-amber-200"
                      >
                        {m.content}
                      </div>
                    );
                  }
                  const senderAgent = m.sender_id ? agentsById[m.sender_id] : null;
                  const agentColor = senderAgent
                    ? getAgentColor(senderAgent.slug || senderAgent.id)
                    : null;
                  const isCollapsed = Boolean(collapsedMsgIds[m.id]);
                  const runId =
                    typeof m.metadata_json?.run_id === "string"
                      ? m.metadata_json.run_id
                      : m.id;
                  const stepsExpanded = Boolean(expandedStepRunIds[runId]);
                  const quotedMsg = m.reply_to_message_id
                    ? messagesById[m.reply_to_message_id]
                    : null;
                  const quotedAuthor = quotedMsg
                    ? quotedMsg.sender_type === "user"
                      ? "usuario"
                      : `@${agentsById[quotedMsg.sender_id || ""]?.slug || "agente"}`
                    : null;

                  return (
                    <div
                      key={m.id}
                      className={`max-w-[85%] sm:max-w-[78%] px-4 py-3 text-sm ${
                        m.sender_type === "user"
                          ? "ml-auto rounded-2xl rounded-br-sm bg-user-bubble border border-indigo-200 dark:border-sky-500/35 text-foreground"
                          : m.message_type === "progress_ack"
                          ? `rounded-2xl rounded-bl-sm bg-surface/80 border border-border-subtle border-l-4 ${
                              agentColor?.borderLeft || "border-l-info"
                            } text-muted italic`
                          : `rounded-2xl rounded-bl-sm bg-ai-bubble border border-border-subtle border-l-4 ${
                              agentColor?.borderLeft || "border-l-accent"
                            } text-foreground shadow-xs`
                      }`}
                    >
                      {quotedMsg && (
                        <div className="mb-2 rounded-lg border-l-2 border-accent/60 bg-elevated/70 px-2.5 py-1 text-xs text-muted">
                          <span className="font-mono font-semibold text-secondary">
                            {quotedAuthor}
                            {quotedMsg.sequence ? ` #${quotedMsg.sequence}` : ""}:
                          </span>{" "}
                          <span className="line-clamp-1">{quotedMsg.content}</span>
                        </div>
                      )}
                      {senderAgent && (
                        <div className="mb-1 flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <p
                              className={`font-mono text-xs font-semibold truncate ${
                                agentColor?.text || "text-accent"
                              }`}
                            >
                              {senderAgent.name} (@{senderAgent.slug})
                            </p>
                            {m.sequence ? (
                              <span className="font-mono text-[10px] text-muted">
                                #{m.sequence}
                              </span>
                            ) : null}
                            {m.isStreaming && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-accent/15 px-2 py-0.5 text-[10px] font-medium text-accent animate-pulse">
                                escribiendo...
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              aria-expanded={!isCollapsed}
                              aria-label={isCollapsed ? "Expandir mensaje" : "Minimizar mensaje"}
                              title={isCollapsed ? "Expandir mensaje" : "Minimizar mensaje"}
                              onClick={() =>
                                setCollapsedMsgIds((prev) => ({
                                  ...prev,
                                  [m.id]: !prev[m.id],
                                }))
                              }
                              className="inline-flex items-center justify-center rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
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
                              title={`Responder a este mensaje de @${senderAgent.slug}`}
                              onClick={() => handleReplyToMessage(m)}
                              className="inline-flex items-center gap-1 rounded-lg px-1.5 py-0.5 text-[11px] font-medium text-muted hover:text-accent hover:bg-elevated transition-colors cursor-pointer"
                            >
                              <Reply className="h-3 w-3" aria-hidden="true" />
                              <span>Responder</span>
                            </button>
                          </div>
                        </div>
                      )}
                      {steps.length > 0 && !isCollapsed && (
                        <div className="mb-2">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedStepRunIds((prev) => ({
                                ...prev,
                                [runId]: !prev[runId],
                              }))
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-elevated/80 px-2 py-0.5 text-[11px] font-medium text-muted hover:text-foreground transition-colors cursor-pointer"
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
                            <div className="mt-1.5 space-y-1 rounded-xl border border-border-subtle bg-elevated/50 p-2 text-xs text-muted italic">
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
                        <ChatMarkdown content={m.content} agentSlugs={agentSlugs} />
                      )}
                    </div>
                  );
                })}

                {activeConvInviteApprovals.map((appr) => {
                  const args = appr.redacted_args_json || {};
                  const targetSlug =
                    typeof args.agent_slug === "string" ? args.agent_slug : "agente";
                  const targetName =
                    typeof args.agent_name === "string" ? args.agent_name : targetSlug;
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
                      className="mx-auto max-w-[92%] sm:max-w-[82%] rounded-2xl border border-indigo-300/80 bg-indigo-50/90 dark:border-indigo-500/45 dark:bg-indigo-500/10 px-4 py-3.5 shadow-xs space-y-2.5"
                    >
                      <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-indigo-950 dark:text-indigo-200">
                        <UserPlus className="h-4 w-4 text-accent shrink-0" aria-hidden="true" />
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
                          onClick={() => void handleDecision(appr, "approved")}
                          className="rounded-xl bg-accent px-3.5 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                        >
                          Aprobar y sumar
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDecision(appr, "rejected")}
                          className="rounded-xl border border-border-strong bg-surface px-3.5 py-1.5 text-xs font-medium text-secondary hover:bg-canvas transition-colors cursor-pointer"
                        >
                          Rechazar
                        </button>
                      </div>
                    </div>
                  );
                })}

                {thinkingParticipants.length > 0 && (() => {
                  const primaryAgent = thinkingParticipants[0];
                  const primaryColor = getAgentColor(primaryAgent.slug || primaryAgent.id);
                  const isSingle = thinkingParticipants.length === 1;
                  const statusVerb =
                    isSingle && primaryAgent.observable_status === "working"
                      ? "trabajando"
                      : "escribiendo";

                  return (
                    <div
                      aria-live="polite"
                      className={`inline-flex flex-wrap items-center gap-2.5 rounded-2xl rounded-bl-sm border border-border-subtle border-l-4 ${
                        isSingle ? primaryColor.borderLeft : "border-l-accent"
                      } bg-surface px-4 py-3 shadow-xs`}
                    >
                      {isSingle ? (
                        <span className="inline-flex items-center gap-1.5 text-xs">
                          <span
                            className={`inline-block h-2 w-2 rounded-full shrink-0 ${primaryColor.dot}`}
                            aria-hidden="true"
                          />
                          <span className={`font-mono font-semibold ${primaryColor.text}`}>
                            {primaryAgent.name} (@{primaryAgent.slug})
                          </span>
                          <span className="font-medium text-muted">está {statusVerb}</span>
                        </span>
                      ) : (
                        <span className="inline-flex flex-wrap items-center gap-1.5 text-xs">
                          {thinkingParticipants.map((ag) => {
                            const agColor = getAgentColor(ag.slug || ag.id);
                            return (
                              <span
                                key={ag.id}
                                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-xs font-medium ${agColor.chip}`}
                              >
                                <span
                                  className={`inline-block h-1.5 w-1.5 rounded-full ${agColor.dot}`}
                                  aria-hidden="true"
                                />
                                @{ag.slug}
                              </span>
                            );
                          })}
                          <span className="font-medium text-muted">están escribiendo</span>
                        </span>
                      )}
                      <span className="inline-flex items-center gap-1" aria-hidden="true">
                        <span className="ai-typing-dot" />
                        <span className="ai-typing-dot" />
                        <span className="ai-typing-dot" />
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          void (currentActiveConv
                            ? handleStopConversationChain()
                            : handleCancelActiveRuns())
                        }
                        className="inline-flex items-center gap-1 rounded-lg border border-red-300 bg-red-50 dark:border-red-500/45 dark:bg-red-500/10 px-2 py-1 text-xs font-medium text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer"
                      >
                        <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Detener charla</span>
                      </button>
                    </div>
                  );
                })()}
                <div ref={messagesEndRef} />
              </div>

              <div className="relative shrink-0 border-t border-border-subtle bg-surface p-4 space-y-2">
                {matchingSlashCommands.length > 0 && activeConv && (
                  <div
                    role="listbox"
                    aria-label="Sugerencias de comandos rápidos"
                    className="rounded-xl border border-border-strong bg-elevated p-1.5 shadow-lg space-y-0.5 max-h-56 overflow-y-auto"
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
                          onMouseEnter={() => setSlashSelectedIdx(idx)}
                          onClick={() => handleApplyQuickCommand(cmd)}
                          className={`w-full text-left rounded-lg px-2.5 py-1.5 text-xs flex items-center justify-between gap-2 transition-colors cursor-pointer ${
                            active
                              ? "bg-accent/15 text-foreground"
                              : "text-secondary hover:bg-surface"
                          }`}
                        >
                          <div className="min-w-0">
                            <span className="font-mono font-semibold text-accent">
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
                <div className="flex flex-wrap items-center justify-between gap-2">
                  {activeConv?.type === "group" && activeParticipants.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-xs text-muted">Mencionar:</span>
                      <button
                        type="button"
                        onClick={() => {
                          setDraftMsg((prev) => `${prev}${prev ? " " : ""}@todos `);
                          chatInputRef.current?.focus();
                        }}
                        className="rounded-full border border-accent/40 bg-accent/10 px-2.5 py-1 font-mono text-xs font-semibold text-accent hover:bg-accent/20 transition-colors cursor-pointer"
                      >
                        @todos
                      </button>
                      {activeParticipants.map((a) => {
                        const agentColor = getAgentColor(a.slug || a.id);
                        return (
                          <button
                            key={a.id}
                            type="button"
                            onClick={() => {
                              setDraftMsg((prev) => `${prev}${prev ? " " : ""}@${a.slug} `);
                              chatInputRef.current?.focus();
                            }}
                            className={`rounded-full border px-2.5 py-1 font-mono text-xs transition-opacity hover:opacity-85 cursor-pointer ${agentColor.chip}`}
                          >
                            @{a.slug}
                          </button>
                        );
                      })}
                    </div>
                  ) : (
                    <span className="text-[11px] text-muted">
                      Tip: escribí <code className="font-mono">/</code> para comandos rápidos
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => setShowQuickCommandsModal(true)}
                    className="inline-flex items-center gap-1 rounded-lg border border-border-subtle bg-elevated px-2.5 py-1 text-xs font-medium text-secondary hover:text-accent hover:border-accent/50 transition-colors cursor-pointer shrink-0"
                  >
                    <Slash className="h-3 w-3" aria-hidden="true" />
                    <span>Comandos ({quickCommands.length})</span>
                  </button>
                </div>
                {replyToMsg && (
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-accent/35 bg-accent/5 px-3 py-1.5 text-xs">
                    <div className="min-w-0 flex items-center gap-1.5">
                      <Reply className="h-3.5 w-3.5 text-accent shrink-0" aria-hidden="true" />
                      <span className="font-mono font-semibold text-accent shrink-0">
                        {replyToMsg.sender_type === "user"
                          ? "usuario"
                          : `@${agentsById[replyToMsg.sender_id || ""]?.slug || "agente"}`}
                        {replyToMsg.sequence ? ` #${replyToMsg.sequence}` : ""}:
                      </span>
                      <span className="truncate text-secondary">{replyToMsg.content}</span>
                    </div>
                    <button
                      type="button"
                      aria-label="Cancelar respuesta citada"
                      onClick={() => setReplyToMsg(null)}
                      className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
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
                <form onSubmit={handleSendMessage} className="flex gap-2">
                  <div className="relative flex-1 min-h-[48px] rounded-2xl border border-border-strong bg-input focus-within:border-accent overflow-hidden">
                    {draftMsg && (
                      <div
                        ref={chatHighlightRef}
                        aria-hidden="true"
                        className="pointer-events-none absolute inset-0 flex items-center px-4 py-2.5 text-sm whitespace-pre overflow-hidden"
                      >
                        {draftSegments.map((seg, idx) =>
                          seg.type === "mention" ? (
                            <span
                              key={idx}
                              className={`underline decoration-current/50 underline-offset-2 ${getAgentColor(seg.slug).text}`}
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
                        setDraftMsg(e.target.value);
                        if (chatHighlightRef.current) {
                          chatHighlightRef.current.scrollLeft = e.currentTarget.scrollLeft;
                        }
                      }}
                      onKeyDown={handleChatInputKeyDown}
                      onScroll={(e) => {
                        if (chatHighlightRef.current) {
                          chatHighlightRef.current.scrollLeft = e.currentTarget.scrollLeft;
                        }
                      }}
                      placeholder={
                        activeConv?.type === "group"
                          ? "Escribí usando @slug para dirigir el turno o / para comandos..."
                          : "Escribí una instrucción para el agente o / para comandos..."
                      }
                      disabled={!activeConv}
                      className={`relative w-full min-h-[48px] bg-transparent px-4 py-2.5 text-sm placeholder:text-muted focus:outline-none disabled:opacity-50 ${
                        draftMsg ? "text-transparent caret-foreground selection:bg-accent/30" : "text-foreground"
                      }`}
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={!activeConv}
                    className="min-h-[48px] inline-flex items-center gap-1.5 rounded-2xl bg-accent px-5 py-2.5 text-sm font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 transition-colors cursor-pointer"
                  >
                    <Send className="h-4 w-4" aria-hidden="true" />
                    <span>Enviar</span>
                  </button>
                </form>
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: PENDING & TASKS */}
        {activeTab === "pending" && (
          <div className="flex-1 overflow-y-auto p-4 sm:p-6 grid grid-cols-1 md:grid-cols-2 gap-6">
            <section className="space-y-4">
              <h2 className="text-sm font-semibold text-amber-800 dark:text-amber-300">
                Requieren Intervención Humana ({pendingHumanCount})
              </h2>

              {approvals.map((appr) => (
                <div
                  key={appr.id}
                  className="rounded-2xl border border-amber-200 dark:border-amber-500/35 border-l-4 border-l-warning bg-surface p-4 shadow-xs space-y-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-amber-900 dark:text-amber-300">
                      Aprobación: {appr.tool_name}.{appr.action_name}
                    </span>
                    <span className="font-mono text-xs uppercase text-amber-700 dark:text-amber-400">
                      {appr.risk_level}
                    </span>
                  </div>
                  <pre className="rounded-xl border border-border-subtle bg-elevated p-2.5 font-mono text-xs text-secondary overflow-x-auto">
                    {JSON.stringify(appr.redacted_args_json, null, 2)}
                  </pre>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => void handleDecision(appr, "approved")}
                      className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl bg-success py-2 text-xs font-semibold text-white hover:opacity-90 transition-opacity cursor-pointer"
                    >
                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Aprobar</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDecision(appr, "rejected")}
                      className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-xl border border-red-300 bg-red-50 dark:border-red-500/45 dark:bg-red-500/10 py-2 text-xs font-semibold text-red-700 dark:text-red-300 hover:bg-red-100 dark:hover:bg-red-500/20 transition-colors cursor-pointer"
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Rechazar</span>
                    </button>
                  </div>
                </div>
              ))}

              {humanInputTasks.map((t) => (
                <div
                  key={t.id}
                  className="rounded-2xl border border-indigo-200 dark:border-sky-500/35 border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-accent">
                      Input requerido: {t.title}
                    </span>
                    <span className="font-mono text-xs uppercase text-accent">{t.priority}</span>
                  </div>
                  <p className="text-xs text-secondary">{t.question_prompt || t.description}</p>
                  <div className="flex gap-2">
                    <input
                      aria-label={`Respuesta para ${t.title}`}
                      value={taskResponses[t.id] || ""}
                      onChange={(e) =>
                        setTaskResponses((prev) => ({ ...prev, [t.id]: e.target.value }))
                      }
                      placeholder="Escribí tu respuesta para reanudar al agente..."
                      className={`flex-1 ${inputBase}`}
                    />
                    <button
                      type="button"
                      onClick={() => void handleRespondTask(t.id)}
                      className="rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                    >
                      Responder
                    </button>
                  </div>
                </div>
              ))}

              {pendingHumanCount === 0 && (
                <p className="text-xs text-muted">
                  No hay aprobaciones ni solicitudes de información pendientes.
                </p>
              )}
            </section>

            <section className="space-y-4">
              <h2 className="text-sm font-semibold text-foreground">
                Tareas del Proyecto ({tasks.length})
              </h2>
              <form onSubmit={handleCreateTask} className="flex gap-2">
                <input
                  aria-label="Título de nueva tarea"
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                  placeholder="Nueva tarea operativa..."
                  className={`flex-1 ${inputBase}`}
                />
                <button
                  type="submit"
                  className="rounded-xl border border-border-strong bg-surface px-3.5 py-2 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  Agregar
                </button>
              </form>
              <ul className="space-y-2">
                {tasks.map((t) => (
                  <li
                    key={t.id}
                    className="rounded-2xl border border-border-subtle bg-surface p-3 text-xs shadow-xs space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-foreground">{t.title}</span>
                      <span className="font-mono text-xs uppercase text-muted">{t.status}</span>
                    </div>
                    {t.human_response && (
                      <p className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
                        Respuesta: {t.human_response}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          </div>
        )}

        {/* TAB 3: BOARD */}
        {activeTab === "board" && (
          <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-6">
            <form
              onSubmit={handleCreateNote}
              className="rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-3"
            >
              <div className="flex flex-col sm:flex-row gap-2">
                <select
                  aria-label="Tipo de nota"
                  value={noteKind}
                  onChange={(e) =>
                    setNoteKind(
                      e.target.value as "finding" | "decision" | "blocker" | "progress"
                    )
                  }
                  className={inputBase}
                >
                  <option value="finding">Finding</option>
                  <option value="decision">Decision</option>
                  <option value="blocker">Blocker</option>
                  <option value="progress">Progress</option>
                </select>
                <input
                  aria-label="Título de la nota"
                  value={noteTitle}
                  onChange={(e) => setNoteTitle(e.target.value)}
                  placeholder="Título de la nota (pasiva, no ejecutable)..."
                  className={`flex-1 ${inputBase}`}
                />
              </div>
              <textarea
                aria-label="Contenido de la nota"
                value={noteContent}
                onChange={(e) => setNoteContent(e.target.value)}
                rows={3}
                placeholder="Hallazgo, decisión o bloqueo..."
                className={`w-full ${inputBase}`}
              />
              <button
                type="submit"
                className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
              >
                Publicar nota
              </button>
            </form>

            <div className="flex flex-wrap items-center gap-2">
              {["all", "finding", "decision", "blocker", "progress"].map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setNoteFilter(k)}
                  className={`rounded-full px-3 py-1.5 text-xs capitalize transition-colors cursor-pointer ${
                    noteFilter === k
                      ? "bg-indigo-50 dark:bg-elevated text-accent font-semibold border border-indigo-200 dark:border-border-subtle"
                      : "text-muted hover:bg-surface"
                  }`}
                >
                  {k}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {visibleNotes.map((n) => (
                <article
                  key={n.id}
                  className="rounded-2xl border border-border-subtle bg-surface p-4 shadow-xs space-y-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-foreground">{n.title}</h3>
                    <span
                      className={`rounded-full border px-2.5 py-0.5 font-mono text-xs uppercase ${
                        NOTE_KIND_BADGE[n.kind] || NOTE_KIND_BADGE.progress
                      }`}
                    >
                      {n.kind}
                    </span>
                  </div>
                  <p className="text-xs text-secondary whitespace-pre-wrap leading-relaxed">
                    {n.content}
                  </p>
                </article>
              ))}
            </div>
          </div>
        )}

        {/* TAB 4: ACTIVITY & METRICS */}
        {activeTab === "activity" && (
          <ActivityPanel
            metrics={metrics}
            activity={activity}
            agents={agents}
            onCancelRun={handleCancelRun}
          />
        )}

        {/* TAB 5: VOICE */}
        {activeTab === "voice" && activeProject && (
          <VoiceCallPanel
            projectId={activeProject.id}
            conversations={conversations}
            agents={agents}
            onRefresh={() => loadProjectData(activeProject.id)}
            onError={setError}
          />
        )}

        {/* TAB 6: ROUTINES */}
        {activeTab === "routines" && activeProject && (
          <RoutinesPanel
            projectId={activeProject.id}
            agents={agents}
            onRefresh={() => loadProjectData(activeProject.id)}
            onError={setError}
          />
        )}

        {/* TAB 4: MEMORY */}
        {activeTab === "memory" && activeProject && (
          <AgentMemoryPanel
            projectId={activeProject.id}
            agents={agents}
            defaultAgentId={currentActiveConv?.participant_agent_ids?.[0] ?? null}
            pendingMemory={pendingMemory}
            activeConversation={currentActiveConv}
            onRefresh={() => loadProjectData(activeProject.id)}
            onError={setError}
          />
        )}

        {/* TAB 7: SETTINGS & INTEGRATIONS */}
        {activeTab === "settings" && activeProject && (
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
            onError={setError}
          />
        )}
        </div>
      </main>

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
          setActiveTab(tab);
        }}
      />
    </div>
  );
}
