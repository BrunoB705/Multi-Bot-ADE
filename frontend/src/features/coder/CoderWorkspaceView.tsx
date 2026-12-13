"use client";

import { Loader2 } from "lucide-react";
import { ReactElement, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useDialog } from "@/components/ThemedDialog";
import {
  AgentProfile,
  apiFetch,
  CLI_PROVIDER_TYPES_SET,
  CoderRepoConfig,
  CoderRepoConfigUpsertRequestBody,
  CodingTaskCreateRequestBody,
  CodingTaskDetail,
  CodingTaskDiff,
  CodingTaskHandoffRequestBody,
  CodingTaskItem,
  CodingTaskRedirectRequestBody,
  CodingTaskRunTestsRequestBody,
  CodingTaskStep,
  DiscardCodingTaskResponse,
  LocalRepoItem,
  LocalReposResponse,
  ProviderItem,
  ProviderModelItem,
  publishCodingTaskBranch,
  PublishBranchRequestBody,
  PublishBranchResponse,
} from "@/lib/api";
import { CoderDiffAndTestsPanel, CoderRightTab } from "./CoderDiffAndTestsPanel";
import { CoderLocalGitModal } from "./CoderLocalGitModal";
import { HandoffTaskModal, NewCodingTaskModal, PublishBranchModal } from "./CoderModals";
import {
  CODER_SIDEBAR_DEFAULT_WIDTH,
  CODER_SIDEBAR_MAX_WIDTH,
  CODER_SIDEBAR_MIN_WIDTH,
  CoderSidebarFilter,
  CoderTasksSidebar,
} from "./CoderTasksSidebar";
import { CoderTaskTimeline } from "./CoderTaskTimeline";
import { CoderEmptyReposState, CoderTopBar } from "./CoderTopBar";

export interface CoderSseEvent {
  type: string;
  payload: Record<string, unknown>;
}

const STORAGE_CODER_SIDEBAR_WIDTH = "ade:coder:tasksSidebarWidth";

export interface CoderWorkspaceViewProps {
  projectId: string;
  agents: AgentProfile[];
  providers: ProviderItem[];
  subscribeCoderSse: (listener: (ev: CoderSseEvent) => void) => () => void;
  onError: (msg: string | null) => void;
}

function parseStepPayload(raw: unknown): CodingTaskStep | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const label = typeof obj.label === "string" ? obj.label : "";
  if (!label) return null;
  return {
    kind: typeof obj.kind === "string" ? obj.kind : "tool",
    tool_name: typeof obj.tool_name === "string" ? obj.tool_name : "tool",
    label,
    status: typeof obj.status === "string" ? obj.status : "running",
    duration_ms: typeof obj.duration_ms === "number" ? obj.duration_ms : null,
    target: typeof obj.target === "string" ? obj.target : "",
  };
}

export function CoderWorkspaceView({
  projectId,
  agents,
  providers,
  subscribeCoderSse,
  onError,
}: CoderWorkspaceViewProps): ReactElement {
  const { confirm } = useDialog();

  const [hostConfigured, setHostConfigured] = useState<boolean | null>(null);
  const [repos, setRepos] = useState<LocalRepoItem[]>([]);
  const [loadingRepos, setLoadingRepos] = useState(false);
  const [selectedRepoRelPath, setSelectedRepoRelPath] = useState("");

  const [tasks, setTasks] = useState<CodingTaskItem[]>([]);
  const [loadingTasks, setLoadingTasks] = useState(false);
  const [sidebarFilter, setSidebarFilter] = useState<CoderSidebarFilter>("active");
  const [coderSidebarWidth, setCoderSidebarWidth] = useState(CODER_SIDEBAR_DEFAULT_WIDTH);
  const [layoutHydrated, setLayoutHydrated] = useState(false);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [selectedTask, setSelectedTask] = useState<CodingTaskDetail | null>(null);
  const [selectedDiff, setSelectedDiff] = useState<CodingTaskDiff | null>(null);
  const [loadingDiff, setLoadingDiff] = useState(false);

  const [rightTab, setRightTab] = useState<CoderRightTab>("diff");
  const [rightCollapsed, setRightCollapsed] = useState(false);

  const [liveBootstrapByTask, setLiveBootstrapByTask] = useState<Record<string, CodingTaskStep[]>>(
    {}
  );
  const [liveStreamByTurn, setLiveStreamByTurn] = useState<Record<string, string>>({});

  const [modelsByProvider, setModelsByProvider] = useState<Record<string, ProviderModelItem[]>>({});
  const [loadingModelsByProvider, setLoadingModelsByProvider] = useState<Record<string, boolean>>(
    {}
  );
  const modelsCacheRef = useRef<Record<string, ProviderModelItem[]>>({});

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [showNewModal, setShowNewModal] = useState(false);
  const [showLocalGitModal, setShowLocalGitModal] = useState(false);
  const [showHandoffModal, setShowHandoffModal] = useState(false);
  const [showPublishModal, setShowPublishModal] = useState(false);

  const selectedTaskIdRef = useRef<string | null>(null);
  selectedTaskIdRef.current = selectedTaskId;
  const projectIdRef = useRef<string>(projectId);
  projectIdRef.current = projectId;
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;

  const reposReqIdRef = useRef(0);
  const tasksReqIdRef = useRef(0);
  const detailReqIdRef = useRef(0);
  const diffReqIdRef = useRef(0);

  const cliProviders = useMemo(
    () => providers.filter((p) => p.is_enabled && CLI_PROVIDER_TYPES_SET.has(p.provider_type)),
    [providers]
  );
  const cliProviderIds = useMemo(() => new Set(cliProviders.map((p) => p.id)), [cliProviders]);
  const cliAgents = useMemo(
    () =>
      agents.filter(
        (a) =>
          a.is_enabled &&
          Boolean(a.provider_connection_id && cliProviderIds.has(a.provider_connection_id))
      ),
    [agents, cliProviderIds]
  );

  const fetchProviderModels = useCallback(
    async (providerId: string, force = false) => {
      if (!providerId) return;
      if (!force && modelsCacheRef.current[providerId] !== undefined) return;
      const reqProjectId = projectId;
      setLoadingModelsByProvider((prev) => ({ ...prev, [providerId]: true }));
      try {
        const list = await apiFetch<ProviderModelItem[]>(
          `/api/v1/projects/${reqProjectId}/providers/${providerId}/models`
        );
        if (projectIdRef.current !== reqProjectId) return;
        modelsCacheRef.current[providerId] = list;
        setModelsByProvider((prev) => ({ ...prev, [providerId]: list }));
      } catch {
        if (projectIdRef.current !== reqProjectId) return;
        modelsCacheRef.current[providerId] = [];
        setModelsByProvider((prev) => ({ ...prev, [providerId]: [] }));
      } finally {
        if (projectIdRef.current === reqProjectId) {
          setLoadingModelsByProvider((prev) => ({ ...prev, [providerId]: false }));
        }
      }
    },
    [projectId]
  );

  const loadLocalRepos = useCallback(async () => {
    const reqId = ++reposReqIdRef.current;
    const reqProjectId = projectId;
    setLoadingRepos(true);
    try {
      const res = await apiFetch<LocalReposResponse>(
        `/api/v1/projects/${reqProjectId}/coder/local-repos`
      );
      if (reqId !== reposReqIdRef.current || projectIdRef.current !== reqProjectId) return;
      setHostConfigured(res.host_projects_configured);
      setRepos(res.repos);
      setSelectedRepoRelPath((prev) => {
        if (prev && res.repos.some((r) => r.rel_path === prev)) return prev;
        return res.repos[0]?.rel_path ?? "";
      });
    } catch (err) {
      if (reqId !== reposReqIdRef.current || projectIdRef.current !== reqProjectId) return;
      onErrorRef.current(
        err instanceof Error ? err.message : "No se pudieron cargar los repositorios locales"
      );
    } finally {
      if (reqId === reposReqIdRef.current && projectIdRef.current === reqProjectId) {
        setLoadingRepos(false);
      }
    }
  }, [projectId]);

  const loadTasks = useCallback(async () => {
    const reqId = ++tasksReqIdRef.current;
    const reqProjectId = projectId;
    setLoadingTasks(true);
    try {
      const qs = new URLSearchParams();
      if (selectedRepoRelPath) qs.set("repo_rel_path", selectedRepoRelPath);
      if (sidebarFilter === "all") qs.set("include_discarded", "true");
      const query = qs.toString();
      const list = await apiFetch<CodingTaskItem[]>(
        `/api/v1/projects/${reqProjectId}/coder/tasks${query ? `?${query}` : ""}`
      );
      if (reqId !== tasksReqIdRef.current || projectIdRef.current !== reqProjectId) return;
      setTasks(list);
      setSelectedTaskId((prev) => {
        if (prev && list.some((t) => t.id === prev)) return prev;
        return list[0]?.id ?? null;
      });
    } catch (err) {
      if (reqId !== tasksReqIdRef.current || projectIdRef.current !== reqProjectId) return;
      onErrorRef.current(
        err instanceof Error ? err.message : "No se pudieron cargar las tareas de código"
      );
    } finally {
      if (reqId === tasksReqIdRef.current && projectIdRef.current === reqProjectId) {
        setLoadingTasks(false);
      }
    }
  }, [projectId, selectedRepoRelPath, sidebarFilter]);

  const loadTaskDetail = useCallback(
    async (taskId: string) => {
      const reqId = ++detailReqIdRef.current;
      const reqProjectId = projectId;
      try {
        const detail = await apiFetch<CodingTaskDetail>(
          `/api/v1/projects/${reqProjectId}/coder/tasks/${taskId}`
        );
        if (
          reqId !== detailReqIdRef.current ||
          projectIdRef.current !== reqProjectId ||
          selectedTaskIdRef.current !== taskId
        ) {
          return;
        }
        setSelectedTask(detail);
        setLiveStreamByTurn((prev) => {
          const next = { ...prev };
          let changed = false;
          const hasRunningTurn = detail.turns.some((t) => t.status === "running");
          for (const t of detail.turns) {
            if (t.status !== "running" && next[t.id] !== undefined) {
              delete next[t.id];
              changed = true;
            }
          }
          if (!hasRunningTurn && next.__active__ !== undefined) {
            delete next.__active__;
            changed = true;
          }
          return changed ? next : prev;
        });
      } catch (err) {
        if (
          reqId !== detailReqIdRef.current ||
          projectIdRef.current !== reqProjectId ||
          selectedTaskIdRef.current !== taskId
        ) {
          return;
        }
        onErrorRef.current(
          err instanceof Error ? err.message : "No se pudo cargar el detalle de la tarea"
        );
      }
    },
    [projectId]
  );

  const loadTaskDiff = useCallback(
    async (taskId: string) => {
      const reqId = ++diffReqIdRef.current;
      const reqProjectId = projectId;
      setLoadingDiff(true);
      try {
        const diffData = await apiFetch<CodingTaskDiff>(
          `/api/v1/projects/${reqProjectId}/coder/tasks/${taskId}/diff`
        );
        if (
          reqId !== diffReqIdRef.current ||
          projectIdRef.current !== reqProjectId ||
          selectedTaskIdRef.current !== taskId
        ) {
          return;
        }
        setSelectedDiff(diffData);
      } catch {
        if (
          reqId !== diffReqIdRef.current ||
          projectIdRef.current !== reqProjectId ||
          selectedTaskIdRef.current !== taskId
        ) {
          return;
        }
        setSelectedDiff(null);
      } finally {
        if (
          reqId === diffReqIdRef.current &&
          projectIdRef.current === reqProjectId &&
          selectedTaskIdRef.current === taskId
        ) {
          setLoadingDiff(false);
        }
      }
    },
    [projectId]
  );

  const loadTasksRef = useRef(loadTasks);
  loadTasksRef.current = loadTasks;
  const loadTaskDetailRef = useRef(loadTaskDetail);
  loadTaskDetailRef.current = loadTaskDetail;
  const loadTaskDiffRef = useRef(loadTaskDiff);
  loadTaskDiffRef.current = loadTaskDiff;

  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORAGE_CODER_SIDEBAR_WIDTH);
      if (saved !== null) {
        const parsed = Number(saved);
        if (!Number.isNaN(parsed)) {
          setCoderSidebarWidth(
            Math.min(CODER_SIDEBAR_MAX_WIDTH, Math.max(CODER_SIDEBAR_MIN_WIDTH, parsed))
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
      localStorage.setItem(STORAGE_CODER_SIDEBAR_WIDTH, String(coderSidebarWidth));
    } catch {
      // Ignorar errores de cuota
    }
  }, [layoutHydrated, coderSidebarWidth]);

  useEffect(() => {
    modelsCacheRef.current = {};
    setModelsByProvider({});
    setLoadingModelsByProvider({});
    setRepos([]);
    setSelectedRepoRelPath("");
    setTasks([]);
    setSelectedTaskId(null);
    setSelectedTask(null);
    setSelectedDiff(null);
    setLiveBootstrapByTask({});
    setLiveStreamByTurn({});
    setHostConfigured(null);
  }, [projectId]);

  useEffect(() => {
    void loadLocalRepos();
  }, [loadLocalRepos]);

  useEffect(() => {
    if (hostConfigured !== true) return;
    void loadTasks();
  }, [hostConfigured, loadTasks]);

  useEffect(() => {
    if (!selectedTaskId) {
      setSelectedTask(null);
      setSelectedDiff(null);
      return;
    }
    void loadTaskDetail(selectedTaskId);
    void loadTaskDiff(selectedTaskId);
  }, [selectedTaskId, loadTaskDetail, loadTaskDiff]);

  useEffect(() => {
    return subscribeCoderSse((ev) => {
      const { type, payload } = ev;
      if (
        type !== "coder_task_step" &&
        type !== "coder_task_delta" &&
        type !== "coder_task_updated" &&
        type !== "coder_task_test_completed"
      ) {
        return;
      }
      if (typeof payload.project_id === "string" && payload.project_id !== projectId) return;
      const taskId = typeof payload.task_id === "string" ? payload.task_id : null;
      if (!taskId) return;

      if (type === "coder_task_step") {
        const step = parseStepPayload(payload.step);
        if (!step) return;
        const turnId = typeof payload.turn_id === "string" ? payload.turn_id : null;
        const isBootstrap = payload.phase === "bootstrap" || step.kind === "bootstrap";

        setTasks((prev) =>
          prev.map((t) => (t.id === taskId ? { ...t, last_step_label: step.label } : t))
        );

        if (taskId === selectedTaskIdRef.current) {
          if (isBootstrap) {
            setLiveBootstrapByTask((prev) => ({
              ...prev,
              [taskId]: [...(prev[taskId] ?? []), step],
            }));
          } else {
            setSelectedTask((prev) => {
              if (!prev || prev.id !== taskId) return prev;
              const targetTurnId = turnId || prev.turns[prev.turns.length - 1]?.id || null;
              if (!targetTurnId) return { ...prev, last_step_label: step.label };
              return {
                ...prev,
                last_step_label: step.label,
                turns: prev.turns.map((t) =>
                  t.id === targetTurnId ? { ...t, steps: [...t.steps, step] } : t
                ),
              };
            });
          }
        }
        return;
      }

      if (type === "coder_task_delta") {
        if (taskId !== selectedTaskIdRef.current) return;
        const delta = typeof payload.delta === "string" ? payload.delta : "";
        if (!delta) return;
        const turnId = typeof payload.turn_id === "string" ? payload.turn_id : "";
        setLiveStreamByTurn((prev) => {
          const key = turnId || "__active__";
          return { ...prev, [key]: (prev[key] ?? "") + delta };
        });
        return;
      }

      if (type === "coder_task_updated") {
        if (payload.status !== "preparing") {
          setLiveBootstrapByTask((prev) => {
            if (!prev[taskId]) return prev;
            const next = { ...prev };
            delete next[taskId];
            return next;
          });
        }
        void loadTasksRef.current();
        if (taskId === selectedTaskIdRef.current) {
          void loadTaskDetailRef.current(taskId);
          void loadTaskDiffRef.current(taskId);
        }
        return;
      }

      if (type === "coder_task_test_completed") {
        void loadTasksRef.current();
        if (taskId === selectedTaskIdRef.current) {
          void loadTaskDetailRef.current(taskId);
          void loadTaskDiffRef.current(taskId);
        }
      }
    });
  }, [subscribeCoderSse, projectId]);

  const counters = useMemo(() => {
    let running = 0;
    let ready = 0;
    let inQa = 0;
    for (const t of tasks) {
      if (t.status === "preparing" || t.status === "queued" || t.status === "running") {
        running += 1;
      } else if (t.status === "ready_for_review") {
        ready += 1;
      } else if (t.status === "in_qa") {
        inQa += 1;
      }
    }
    return { running, ready, inQa };
  }, [tasks]);

  async function handleSaveRepoConfig(body: CoderRepoConfigUpsertRequestBody) {
    onError(null);
    try {
      await apiFetch<CoderRepoConfig>(`/api/v1/projects/${projectId}/coder/repos/config`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      await loadLocalRepos();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar la configuración del repo");
      throw err;
    }
  }

  async function handleCreateTask(body: CodingTaskCreateRequestBody) {
    onError(null);
    const created = await apiFetch<CodingTaskDetail>(
      `/api/v1/projects/${projectId}/coder/tasks`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    );
    const repoChanged = Boolean(selectedRepoRelPath && selectedRepoRelPath !== body.repo_rel_path);
    if (repoChanged) {
      setSelectedRepoRelPath(body.repo_rel_path);
    }
    if (sidebarFilter === "published") {
      setSidebarFilter("active");
    }
    setSelectedTaskId(created.id);
    setSelectedTask(created);
    if (!repoChanged) {
      await loadTasks();
    }
  }

  async function handleStopTask() {
    if (!selectedTask) return;
    setBusyAction("stop");
    onError(null);
    try {
      await apiFetch<CodingTaskItem>(
        `/api/v1/projects/${projectId}/coder/tasks/${selectedTask.id}/stop`,
        { method: "POST" }
      );
      await Promise.all([loadTasks(), loadTaskDetail(selectedTask.id), loadTaskDiff(selectedTask.id)]);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo detener la tarea");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleRedirectTask(body: CodingTaskRedirectRequestBody): Promise<boolean> {
    if (!selectedTask) return false;
    setBusyAction("redirect");
    onError(null);
    try {
      const updated = await apiFetch<CodingTaskDetail>(
        `/api/v1/projects/${projectId}/coder/tasks/${selectedTask.id}/redirect`,
        { method: "POST", body: JSON.stringify(body) }
      );
      setSelectedTask(updated);
      await loadTasks();
      return true;
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo redirigir la tarea");
      return false;
    } finally {
      setBusyAction(null);
    }
  }

  async function handleHandoffTask(body: CodingTaskHandoffRequestBody) {
    if (!selectedTask) return;
    onError(null);
    const updated = await apiFetch<CodingTaskDetail>(
      `/api/v1/projects/${projectId}/coder/tasks/${selectedTask.id}/handoff`,
      { method: "POST", body: JSON.stringify(body) }
    );
    setSelectedTask(updated);
    await loadTasks();
  }

  async function handleRunTests(body: CodingTaskRunTestsRequestBody = {}) {
    if (!selectedTask) return;
    setBusyAction("run-tests");
    setRightCollapsed(false);
    setRightTab("tests");
    onError(null);
    try {
      await apiFetch<CodingTaskItem>(
        `/api/v1/projects/${projectId}/coder/tasks/${selectedTask.id}/run-tests`,
        { method: "POST", body: JSON.stringify(body) }
      );
      await Promise.all([loadTasks(), loadTaskDetail(selectedTask.id)]);
      if (body.save_as_repo_default) {
        await loadLocalRepos();
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudieron ejecutar los tests");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleSendTestFailureToAgent() {
    if (!selectedTask) return;
    const excerpt = (selectedTask.last_test_output ?? "").slice(-4000).trim();
    const cmd = selectedTask.test_command || "los tests";
    const prompt = [
      `Los tests fallaron al ejecutar \`${cmd}\`. Analizá el error, corregilo en el sandbox y volvé a verificar:`,
      excerpt ? `\n\`\`\`\n${excerpt}\n\`\`\`` : "",
    ].join("");
    await handleRedirectTask({
      instruction: prompt,
      model_id: selectedTask.model_id,
      reasoning_effort: selectedTask.reasoning_effort ?? "default",
      provider_connection_id: selectedTask.provider_connection_id,
    });
  }

  async function handlePublishBranch(
    body: PublishBranchRequestBody
  ): Promise<PublishBranchResponse> {
    if (!selectedTask) throw new Error("No hay tarea seleccionada");
    onError(null);
    const res = await publishCodingTaskBranch(projectId, selectedTask.id, body);
    if (res.status === "published") {
      await Promise.all([loadTasks(), loadTaskDetail(selectedTask.id), loadTaskDiff(selectedTask.id)]);
    }
    return res;
  }

  async function handleDiscardTask() {
    if (!selectedTask) return;
    const ok = await confirm({
      title: "Descartar tarea de código",
      message: `Se eliminará el sandbox aislado de "${selectedTask.title}" (rama ${selectedTask.branch_name}). Si ya publicaste la rama en tu repo local, esa rama no se borra.`,
      confirmLabel: "Descartar sandbox",
      cancelLabel: "Cancelar",
      destructive: true,
    });
    if (!ok) return;

    setBusyAction("discard");
    onError(null);
    try {
      await apiFetch<DiscardCodingTaskResponse>(
        `/api/v1/projects/${projectId}/coder/tasks/${selectedTask.id}`,
        { method: "DELETE" }
      );
      setSelectedTask(null);
      setSelectedDiff(null);
      setSelectedTaskId(null);
      await loadTasks();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo descartar la tarea");
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-canvas text-foreground">
      <CoderTopBar
        hostConfigured={hostConfigured}
        repos={repos}
        loadingRepos={loadingRepos}
        selectedRepoRelPath={selectedRepoRelPath}
        onSelectRepo={setSelectedRepoRelPath}
        onRefreshRepos={loadLocalRepos}
        onSaveRepoConfig={handleSaveRepoConfig}
        counters={counters}
        rightCollapsed={rightCollapsed}
        onExpandRight={() => setRightCollapsed(false)}
        onOpenLocalGit={() => setShowLocalGitModal(true)}
        onNewTask={() => setShowNewModal(true)}
      />

      {hostConfigured === null ? (
        <div className="flex flex-1 items-center justify-center gap-2 text-xs text-muted">
          <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden="true" />
          <span>Detectando repositorios locales…</span>
        </div>
      ) : hostConfigured === false ? (
        <CoderEmptyReposState
          kind="unconfigured"
          loading={loadingRepos}
          onRetry={loadLocalRepos}
        />
      ) : repos.length === 0 ? (
        <CoderEmptyReposState kind="no_repos" loading={loadingRepos} onRetry={loadLocalRepos} />
      ) : (
        <div className="flex flex-1 min-h-0 flex-col lg:flex-row overflow-hidden">
          <CoderTasksSidebar
            tasks={tasks}
            selectedTaskId={selectedTaskId}
            onSelectTask={setSelectedTaskId}
            filter={sidebarFilter}
            onFilterChange={setSidebarFilter}
            loading={loadingTasks}
            width={coderSidebarWidth}
            onWidthChange={setCoderSidebarWidth}
          />

          <CoderTaskTimeline
            task={selectedTask}
            liveBootstrapSteps={selectedTask ? liveBootstrapByTask[selectedTask.id] ?? [] : []}
            liveStreamByTurn={liveStreamByTurn}
            cliProviders={cliProviders}
            modelsByProvider={modelsByProvider}
            onFetchProviderModels={fetchProviderModels}
            busyAction={busyAction}
            onStop={handleStopTask}
            onRedirect={handleRedirectTask}
            onOpenHandoff={() => setShowHandoffModal(true)}
            onRunTestsQuick={() => handleRunTests({})}
            onOpenPublish={() => setShowPublishModal(true)}
            onDiscard={handleDiscardTask}
            onCreateNewTask={() => setShowNewModal(true)}
          />

          {!rightCollapsed && (
            <CoderDiffAndTestsPanel
              projectId={projectId}
              task={selectedTask}
              diff={selectedDiff}
              loadingDiff={loadingDiff}
              activeTab={rightTab}
              onTabChange={setRightTab}
              onRefreshDiff={async () => {
                if (selectedTask) await loadTaskDiff(selectedTask.id);
              }}
              runningTests={busyAction === "run-tests"}
              onRunTests={handleRunTests}
              onSendTestFailureToAgent={handleSendTestFailureToAgent}
              sendingFailure={busyAction === "redirect"}
              onCollapse={() => setRightCollapsed(true)}
            />
          )}
        </div>
      )}

      <NewCodingTaskModal
        open={showNewModal}
        onClose={() => setShowNewModal(false)}
        repos={repos}
        activeRepoRelPath={selectedRepoRelPath}
        cliAgents={cliAgents}
        cliProviders={cliProviders}
        modelsByProvider={modelsByProvider}
        loadingProviders={loadingModelsByProvider}
        onFetchProviderModels={fetchProviderModels}
        onSubmit={handleCreateTask}
      />

      <HandoffTaskModal
        open={showHandoffModal}
        onClose={() => setShowHandoffModal(false)}
        task={selectedTask}
        cliAgents={cliAgents}
        cliProviders={cliProviders}
        modelsByProvider={modelsByProvider}
        loadingProviders={loadingModelsByProvider}
        onFetchProviderModels={fetchProviderModels}
        onSubmit={handleHandoffTask}
      />

      <PublishBranchModal
        open={showPublishModal}
        onClose={() => setShowPublishModal(false)}
        task={selectedTask}
        onPublish={handlePublishBranch}
      />

      <CoderLocalGitModal
        open={showLocalGitModal}
        projectId={projectId}
        repo={repos.find((r) => r.rel_path === selectedRepoRelPath) ?? null}
        onClose={() => setShowLocalGitModal(false)}
        onRepoMutated={loadLocalRepos}
        onError={onError}
      />
    </div>
  );
}
