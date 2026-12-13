"use client";

import { Brain, Cpu, KeyRound, Pencil, RefreshCw, Server, Shield, Sparkles, Trash2 } from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useDialog } from "@/components/ThemedDialog";
import { AgentToolsChecklist } from "@/features/settings/AgentToolsChecklist";
import { ChannelsBridgeSection } from "@/features/settings/ChannelsBridgeSection";
import { GitAndHandoffsSection } from "@/features/settings/GitAndHandoffsSection";
import { SkillsSection } from "@/features/settings/SkillsSection";
import {
  AgentMemoryItem,
  AgentPresetItem,
  AgentProfile,
  apiFetch,
  DiscoveredMcpTool,
  LocalProviderDiscoveryItem,
  McpServerItem,
  Project,
  ProviderItem,
  ProviderModelItem,
  SecretItem,
  ToolCatalogItem,
  ToolPermissionItem,
} from "@/lib/api";

interface SettingsPanelProps {
  projectId: string;
  project?: Project | null;
  agents: AgentProfile[];
  agentPresets?: AgentPresetItem[];
  onRefreshAgents: () => Promise<void>;
  onProjectUpdated?: (updated: Project) => void;
  onOpenOnboarding?: () => void;
  onError: (msg: string | null) => void;
}

const inputClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";
const selectClass =
  "w-full rounded-xl border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground focus:border-accent";

const OPENCODE_GO_ROLE_RECOMMENDATIONS: Array<{
  role: string;
  slug: string;
  mediumLow: string;
  low: string;
  note: string;
}> = [
  {
    role: "Coordinador",
    slug: "coordinator",
    mediumLow: "glm-5.3",
    low: "glm-5.3-flash",
    note: "Planificación, síntesis y enrutamiento de turnos sin gastar de más.",
  },
  {
    role: "Investigador",
    slug: "researcher",
    mediumLow: "deepseek-v4.1-flash",
    low: "deepseek-v4.1-flash",
    note: "Lectura de contexto amplio y análisis comparativo.",
  },
  {
    role: "Coder",
    slug: "coder",
    mediumLow: "deepseek-v4.1-flash",
    low: "mimo-v2.6-flash",
    note: "Implementación y edición precisa de código multi-archivo.",
  },
  {
    role: "Backend",
    slug: "backend",
    mediumLow: "qwen3.8-flash",
    low: "qwen3.8-flash",
    note: "APIs, SQL, migraciones y lógica de negocio.",
  },
  {
    role: "Frontend",
    slug: "frontend",
    mediumLow: "claude-haiku-5.5",
    low: "minimax-m3.1-flash",
    note: "UI, componentes React/Tailwind y accesibilidad.",
  },
  {
    role: "Reviewer",
    slug: "reviewer",
    mediumLow: "deepseek-v4.1-flash",
    low: "glm-5.3-flash",
    note: "Detección de regresiones, bordes y seguridad.",
  },
  {
    role: "QA",
    slug: "qa",
    mediumLow: "mimo-v2.6-flash",
    low: "mimo-v2.6-flash",
    note: "Diseño de casos de prueba y verificación de criterios.",
  },
];

export function SettingsPanel({
  projectId,
  project = null,
  agents,
  agentPresets = [],
  onRefreshAgents,
  onProjectUpdated,
  onOpenOnboarding,
  onError,
}: SettingsPanelProps) {
  const { confirm } = useDialog();
  const [secrets, setSecrets] = useState<SecretItem[]>([]);
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerItem[]>([]);
  const [catalog, setCatalog] = useState<ToolCatalogItem[]>([]);

  const [secName, setSecName] = useState("");
  const [secValue, setSecValue] = useState("");

  const [provName, setProvName] = useState("");
  const [provType, setProvType] = useState("opencode_cli");
  const [provUrl, setProvUrl] = useState("https://opencode.ai/zen/go/v1");
  const [provCredId, setProvCredId] = useState("");
  const [editingProvId, setEditingProvId] = useState<string | null>(null);
  const [providerModelProbe, setProviderModelProbe] = useState<
    Record<string, { loading?: boolean; count?: number; sample?: string[]; error?: string }>
  >({});
  const [localDiscovery, setLocalDiscovery] = useState<LocalProviderDiscoveryItem[]>([]);
  const [discoveringLocal, setDiscoveringLocal] = useState(false);
  const [localDiscoveryChecked, setLocalDiscoveryChecked] = useState(false);
  const [worktreeRefreshTick, setWorktreeRefreshTick] = useState(0);

  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"streamable_http" | "stdio">("streamable_http");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpCommand, setMcpCommand] = useState("npx");
  const [mcpArgs, setMcpArgs] = useState("");
  const [mcpEnvText, setMcpEnvText] = useState("");
  const [mcpSecretEnvKey, setMcpSecretEnvKey] = useState("");
  const [mcpSecretCredId, setMcpSecretCredId] = useState("");
  const [mcpCredId, setMcpCredId] = useState("");

  const [permAgentId, setPermAgentId] = useState("");
  const [permToolFull, setPermToolFull] = useState("github.get_issue");
  const [permPolicy, setPermPolicy] = useState<"allow_auto" | "require_approval" | "deny">(
    "allow_auto"
  );
  const [permRepos, setPermRepos] = useState("");
  const [permCredId, setPermCredId] = useState("");
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [agentPermissions, setAgentPermissions] = useState<ToolPermissionItem[]>([]);
  const [discoveredMcpTools, setDiscoveredMcpTools] = useState<DiscoveredMcpTool[]>([]);
  const [discoveringMcpId, setDiscoveringMcpId] = useState<string | null>(null);

  const [editAgentId, setEditAgentId] = useState("");
  const [editProviderId, setEditProviderId] = useState("");
  const [editModelId, setEditModelId] = useState("");
  const [editTalkerModelId, setEditTalkerModelId] = useState("");
  const [editReasoningEffort, setEditReasoningEffort] = useState("");
  const [editAcpPermissionMode, setEditAcpPermissionMode] = useState("balanced");
  const [editInstructions, setEditInstructions] = useState("");
  const [editMaxSteps, setEditMaxSteps] = useState(8);
  const [editDailyBudget, setEditDailyBudget] = useState("");
  const [editIsEnabled, setEditIsEnabled] = useState(true);
  const [agentSavedMsg, setAgentSavedMsg] = useState<string | null>(null);
  const [providerModels, setProviderModels] = useState<ProviderModelItem[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);

  const [memoryEntries, setMemoryEntries] = useState<AgentMemoryItem[]>([]);
  const [editAgentPermissions, setEditAgentPermissions] = useState<ToolPermissionItem[]>([]);
  const [memKey, setMemKey] = useState("");
  const [memContent, setMemContent] = useState("");

  const [directorProviderId, setDirectorProviderId] = useState(
    project?.turn_director_provider_connection_id || ""
  );
  const [directorModelId, setDirectorModelId] = useState(
    project?.turn_director_model_id || ""
  );
  const [responseStyle, setResponseStyle] = useState<"warm" | "direct" | "detailed">(
    (project?.response_style as "warm" | "direct" | "detailed") || "warm"
  );
  const [savingStyle, setSavingStyle] = useState(false);
  const [styleSavedMsg, setStyleSavedMsg] = useState<string | null>(null);
  const [enablingDefaultTools, setEnablingDefaultTools] = useState(false);
  const [directorModels, setDirectorModels] = useState<ProviderModelItem[]>([]);
  const [loadingDirectorModels, setLoadingDirectorModels] = useState(false);
  const [savingDirector, setSavingDirector] = useState(false);
  const [directorSavedMsg, setDirectorSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    setDirectorProviderId(project?.turn_director_provider_connection_id || "");
    setDirectorModelId(project?.turn_director_model_id || "");
    setResponseStyle((project?.response_style as "warm" | "direct" | "detailed") || "warm");
  }, [
    project?.id,
    project?.turn_director_provider_connection_id,
    project?.turn_director_model_id,
    project?.response_style,
  ]);

  const loadDirectorProviderModels = useCallback(
    async (providerId: string) => {
      if (!providerId) {
        setDirectorModels([]);
        return;
      }
      setLoadingDirectorModels(true);
      try {
        const list = await apiFetch<ProviderModelItem[]>(
          `/api/v1/projects/${projectId}/providers/${providerId}/models`
        );
        setDirectorModels(list);
      } catch {
        setDirectorModels([]);
      } finally {
        setLoadingDirectorModels(false);
      }
    },
    [projectId]
  );

  useEffect(() => {
    void loadDirectorProviderModels(directorProviderId);
  }, [directorProviderId, loadDirectorProviderModels]);

  async function handleSaveResponseStyle(nextStyle: "warm" | "direct" | "detailed") {
    setResponseStyle(nextStyle);
    onError(null);
    setStyleSavedMsg(null);
    setSavingStyle(true);
    try {
      const updated = await apiFetch<Project>(`/api/v1/projects/${projectId}`, {
        method: "PATCH",
        body: JSON.stringify({ response_style: nextStyle }),
      });
      onProjectUpdated?.(updated);
      const label =
        nextStyle === "warm"
          ? "Cercano / Natural"
          : nextStyle === "direct"
          ? "Directo / Técnico"
          : "Detallado";
      setStyleSavedMsg(`Tono guardado: ${label}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el tono del equipo");
    } finally {
      setSavingStyle(false);
    }
  }

  async function handleEnableDefaultTools(agentId: string) {
    if (!agentId) return;
    onError(null);
    setSavedMsg(null);
    setEnablingDefaultTools(true);
    try {
      const res = await apiFetch<{ granted_count: number; tools: string[] }>(
        `/api/v1/projects/${projectId}/agents/${agentId}/enable-default-tools`,
        { method: "POST" }
      );
      await loadAgentPermissions(agentId);
      setSavedMsg(
        res.granted_count > 0
          ? `Se habilitaron ${res.granted_count} herramientas base (tasks, board, lectura sandbox).`
          : "Este agente ya tenía todas las herramientas base habilitadas."
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudieron habilitar las herramientas base");
    } finally {
      setEnablingDefaultTools(false);
    }
  }

  async function handleSaveTurnDirector(e: FormEvent) {
    e.preventDefault();
    onError(null);
    setDirectorSavedMsg(null);
    setSavingDirector(true);
    try {
      const updated = await apiFetch<Project>(`/api/v1/projects/${projectId}`, {
        method: "PATCH",
        body: JSON.stringify({
          turn_director_provider_connection_id: directorProviderId || null,
          turn_director_model_id: directorModelId.trim() || null,
        }),
      });
      onProjectUpdated?.(updated);
      setDirectorSavedMsg(
        updated.turn_director_model_id
          ? `Director configurado con ${updated.turn_director_model_id}`
          : "Director en modo automático (usa el modelo del agente activo)"
      );
    } catch (err) {
      onError(
        err instanceof Error
          ? err.message
          : "No se pudo guardar la configuración del Director de turnos"
      );
    } finally {
      setSavingDirector(false);
    }
  }

  const loadSettings = useCallback(async () => {
    try {
      const [secList, provList, mcpList, catList] = await Promise.all([
        apiFetch<SecretItem[]>(`/api/v1/projects/${projectId}/secrets`),
        apiFetch<ProviderItem[]>(`/api/v1/projects/${projectId}/providers`),
        apiFetch<McpServerItem[]>(`/api/v1/projects/${projectId}/mcp-servers`),
        apiFetch<ToolCatalogItem[]>(`/api/v1/projects/${projectId}/tools/catalog`),
      ]);
      setSecrets(secList);
      setProviders(provList);
      setMcpServers(mcpList);
      setCatalog(catList);

      const enabledMcps = mcpList.filter((m) => m.is_enabled);
      if (enabledMcps.length > 0) {
        const discovered = await Promise.all(
          enabledMcps.map((srv) =>
            apiFetch<DiscoveredMcpTool[]>(
              `/api/v1/projects/${projectId}/mcp-servers/${srv.id}/tools`
            ).catch(() => [] as DiscoveredMcpTool[])
          )
        );
        const merged = discovered.flat();
        if (merged.length > 0) {
          setDiscoveredMcpTools(merged);
        }
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "Error al cargar configuración");
    }
  }, [projectId, onError]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  async function handleCreateSecret(e: FormEvent) {
    e.preventDefault();
    if (!secName.trim() || !secValue.trim()) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/secrets`, {
        method: "POST",
        body: JSON.stringify({ name: secName.trim(), kind: "token", value: secValue.trim() }),
      });
      setSecName("");
      setSecValue("");
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el secreto");
    }
  }

  async function handleDiscoverLocalProviders() {
    setDiscoveringLocal(true);
    setLocalDiscoveryChecked(false);
    onError(null);
    try {
      const list = await apiFetch<LocalProviderDiscoveryItem[]>(
        `/api/v1/projects/${projectId}/providers/discover-local`
      );
      setLocalDiscovery(list);
      setLocalDiscoveryChecked(true);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo detectar servidores locales");
    } finally {
      setDiscoveringLocal(false);
    }
  }

  async function handleQuickAddDiscoveredProvider(item: LocalProviderDiscoveryItem) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/providers`, {
        method: "POST",
        body: JSON.stringify({
          name: item.name,
          provider_type: item.provider_type,
          base_url: item.base_url,
          credential_id: null,
        }),
      });
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo registrar el proveedor local");
    }
  }

  async function handleCreateProvider(e: FormEvent) {
    e.preventDefault();
    const resolvedUrl =
      provType === "gemini_acp" && !provUrl.trim()
        ? "acp://gemini-cli"
        : provType === "antigravity_acp" && !provUrl.trim()
          ? "acp://antigravity-cli"
          : provType === "claude_code_cli" && !provUrl.trim()
            ? "cli://claude-code"
            : provType === "codex_cli" && !provUrl.trim()
              ? "cli://codex"
              : provUrl.trim();
    if (!provName.trim() || !resolvedUrl) return;
    onError(null);
    try {
      if (editingProvId) {
        await apiFetch(`/api/v1/projects/${projectId}/providers/${editingProvId}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: provName.trim(),
            provider_type: provType,
            base_url: resolvedUrl,
            credential_id: provCredId || null,
          }),
        });
        setEditingProvId(null);
      } else {
        await apiFetch(`/api/v1/projects/${projectId}/providers`, {
          method: "POST",
          body: JSON.stringify({
            name: provName.trim(),
            provider_type: provType,
            base_url: resolvedUrl,
            credential_id: provCredId || null,
          }),
        });
      }
      setProvName("");
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el proveedor");
    }
  }

  function handleStartEditProvider(p: ProviderItem) {
    setEditingProvId(p.id);
    setProvName(p.name);
    setProvType(p.provider_type);
    setProvUrl(p.base_url);
    setProvCredId(p.credential_id || "");
  }

  async function handleProbeProviderModels(provider: ProviderItem) {
    setProviderModelProbe((prev) => ({
      ...prev,
      [provider.id]: { loading: true },
    }));
    try {
      const list = await apiFetch<ProviderModelItem[]>(
        `/api/v1/projects/${projectId}/providers/${provider.id}/models`
      );
      setProviderModelProbe((prev) => ({
        ...prev,
        [provider.id]: {
          loading: false,
          count: list.length,
          sample: list.slice(0, 4).map((m) => m.id),
        },
      }));
    } catch (err) {
      setProviderModelProbe((prev) => ({
        ...prev,
        [provider.id]: {
          loading: false,
          error: err instanceof Error ? err.message : "No se pudieron listar modelos",
        },
      }));
    }
  }

  async function handleCreateMcp(e: FormEvent) {
    e.preventDefault();
    if (!mcpName.trim()) return;
    if (mcpTransport === "streamable_http" && !mcpUrl.trim()) return;
    if (mcpTransport === "stdio" && !mcpCommand.trim()) return;
    onError(null);

    const parsedArgs: string[] = [];
    if (mcpTransport === "stdio" && mcpArgs.trim()) {
      const matches = mcpArgs.match(/(?:[^\s"']+|"[^"]*"|'[^']*')+/g) || [];
      for (const tok of matches) {
        const unquoted =
          (tok.startsWith('"') && tok.endsWith('"')) ||
          (tok.startsWith("'") && tok.endsWith("'"))
            ? tok.slice(1, -1)
            : tok;
        if (unquoted) parsedArgs.push(unquoted);
      }
    }

    const parsedEnv: Record<string, string> = {};
    if (mcpTransport === "stdio" && mcpEnvText.trim()) {
      for (const line of mcpEnvText.split(/\r?\n/)) {
        const idx = line.indexOf("=");
        if (idx > 0) {
          const k = line.slice(0, idx).trim();
          const v = line.slice(idx + 1).trim();
          if (k) parsedEnv[k] = v;
        }
      }
    }

    const envSecretRefs: Record<string, string> = {};
    if (mcpTransport === "stdio" && mcpSecretEnvKey.trim() && mcpSecretCredId) {
      envSecretRefs[mcpSecretEnvKey.trim()] = mcpSecretCredId;
    }

    try {
      await apiFetch(`/api/v1/projects/${projectId}/mcp-servers`, {
        method: "POST",
        body: JSON.stringify(
          mcpTransport === "stdio"
            ? {
                name: mcpName.trim().toLowerCase(),
                transport: "stdio",
                command: mcpCommand.trim(),
                args_json: parsedArgs,
                env_json: parsedEnv,
                env_secret_refs_json: envSecretRefs,
              }
            : {
                name: mcpName.trim().toLowerCase(),
                transport: "streamable_http",
                url: mcpUrl.trim(),
                credential_id: mcpCredId || null,
              }
        ),
      });
      setMcpName("");
      setMcpUrl("");
      setMcpArgs("");
      setMcpEnvText("");
      setMcpSecretEnvKey("");
      setMcpSecretCredId("");
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo registrar el servidor MCP");
    }
  }

  const loadAgentPermissions = useCallback(
    async (agentId: string) => {
      if (!agentId) {
        setAgentPermissions([]);
        return;
      }
      try {
        const list = await apiFetch<ToolPermissionItem[]>(
          `/api/v1/projects/${projectId}/agents/${agentId}/permissions`
        );
        setAgentPermissions(list);
      } catch (err) {
        onError(err instanceof Error ? err.message : "Error al cargar permisos del agente");
      }
    },
    [projectId, onError]
  );

  const loadEditAgentPermissions = useCallback(
    async (agentId: string) => {
      if (!agentId) {
        setEditAgentPermissions([]);
        return;
      }
      try {
        const list = await apiFetch<ToolPermissionItem[]>(
          `/api/v1/projects/${projectId}/agents/${agentId}/permissions`
        );
        setEditAgentPermissions(list);
      } catch (err) {
        onError(err instanceof Error ? err.message : "Error al cargar herramientas del agente");
      }
    },
    [projectId, onError]
  );

  const loadAgentMemory = useCallback(
    async (agentId: string) => {
      if (!agentId) {
        setMemoryEntries([]);
        return;
      }
      try {
        const list = await apiFetch<AgentMemoryItem[]>(
          `/api/v1/projects/${projectId}/agents/${agentId}/memory`
        );
        setMemoryEntries(list);
      } catch (err) {
        onError(err instanceof Error ? err.message : "Error al cargar memoria del agente");
      }
    },
    [projectId, onError]
  );

  async function handleDeleteSecret(secret: SecretItem) {
    const ok = await confirm({
      title: "Eliminar secreto",
      message: `¿Eliminar el secreto "${secret.name}"?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/secrets/${secret.id}`, {
        method: "DELETE",
      });
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar el secreto");
    }
  }

  async function handleDeleteProvider(provider: ProviderItem) {
    const ok = await confirm({
      title: "Eliminar proveedor",
      message: `¿Eliminar el proveedor "${provider.name}"?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/providers/${provider.id}`, {
        method: "DELETE",
      });
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar el proveedor");
    }
  }

  async function handleDeleteMcp(server: McpServerItem) {
    const ok = await confirm({
      title: "Eliminar servidor MCP",
      message: `¿Eliminar el servidor MCP "mcp:${server.name}"?`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    try {
      await apiFetch(`/api/v1/projects/${projectId}/mcp-servers/${server.id}`, {
        method: "DELETE",
      });
      setDiscoveredMcpTools((prev) =>
        prev.filter((t) => t.tool_name !== `mcp:${server.name}`)
      );
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar el servidor MCP");
    }
  }

  async function handleDiscoverMcpTools(server: McpServerItem) {
    onError(null);
    setDiscoveringMcpId(server.id);
    try {
      const tools = await apiFetch<DiscoveredMcpTool[]>(
        `/api/v1/projects/${projectId}/mcp-servers/${server.id}/tools`
      );
      setDiscoveredMcpTools((prev) => {
        const others = prev.filter((t) => t.tool_name !== `mcp:${server.name}`);
        return [...others, ...tools];
      });
      setSavedMsg(
        `Descubiertas ${tools.length} herramienta(s) en mcp:${server.name}. Ya podés asignar permisos.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudieron descubrir tools MCP");
    } finally {
      setDiscoveringMcpId(null);
    }
  }

  async function handleDeletePermission(perm: ToolPermissionItem) {
    if (!permAgentId) return;
    onError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${permAgentId}/permissions/${perm.id}`,
        { method: "DELETE" }
      );
      await loadAgentPermissions(permAgentId);
      if (editAgentId === permAgentId) {
        await loadEditAgentPermissions(editAgentId);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar el permiso");
    }
  }

  async function handleUpsertMemory(e: FormEvent) {
    e.preventDefault();
    if (!editAgentId || !memKey.trim() || !memContent.trim()) return;
    onError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${editAgentId}/memory/${encodeURIComponent(
          memKey.trim()
        )}`,
        {
          method: "PUT",
          body: JSON.stringify({ content: memContent.trim() }),
        }
      );
      setMemKey("");
      setMemContent("");
      await loadAgentMemory(editAgentId);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar la memoria");
    }
  }

  async function handleDeleteMemory(key: string) {
    if (!editAgentId) return;
    onError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/agents/${editAgentId}/memory/${encodeURIComponent(key)}`,
        { method: "DELETE" }
      );
      await loadAgentMemory(editAgentId);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la memoria");
    }
  }

  async function handleGrantPermission(e: FormEvent) {
    e.preventDefault();
    if (!permAgentId || !permToolFull.includes(".")) return;
    onError(null);
    setSavedMsg(null);
    const [toolName, ...rest] = permToolFull.split(".");
    const actionName = rest.join(".");
    const constraints: Record<string, unknown> = {};
    if (permRepos.trim()) {
      constraints.allowed_repos = permRepos
        .split(",")
        .map((r) => r.trim())
        .filter(Boolean);
    }
    if (permCredId) {
      constraints.credential_id = permCredId;
    }
    const mcpMatch = discoveredMcpTools.find((t) => t.full_name === permToolFull);
    if (mcpMatch) {
      if (mcpMatch.input_schema) constraints.input_schema = mcpMatch.input_schema;
      if (mcpMatch.description) constraints.description = mcpMatch.description;
    }
    try {
      await apiFetch(`/api/v1/projects/${projectId}/agents/${permAgentId}/permissions`, {
        method: "PUT",
        body: JSON.stringify({
          tool_name: toolName,
          action_name: actionName,
          policy: permPolicy,
          constraints_json: constraints,
        }),
      });
      setSavedMsg(`Permiso actualizado: ${permToolFull} -> ${permPolicy}`);
      await loadAgentPermissions(permAgentId);
      if (editAgentId === permAgentId) {
        await loadEditAgentPermissions(editAgentId);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el permiso");
    }
  }

  const loadProviderModels = useCallback(
    async (providerId: string) => {
      if (!providerId) {
        setProviderModels([]);
        return;
      }
      setLoadingModels(true);
      try {
        const list = await apiFetch<ProviderModelItem[]>(
          `/api/v1/projects/${projectId}/providers/${providerId}/models`
        );
        setProviderModels(list);
      } catch {
        setProviderModels([]);
      } finally {
        setLoadingModels(false);
      }
    },
    [projectId]
  );

  function handleSelectAgentToEdit(agentId: string) {
    setEditAgentId(agentId);
    setAgentSavedMsg(null);
    const ag = agents.find((a) => a.id === agentId);
    if (ag) {
      const pid = ag.provider_connection_id || "";
      setEditProviderId(pid);
      setEditModelId(ag.model_id || "");
      setEditTalkerModelId(ag.talker_model_id || "");
      const effort = ag.config_json?.reasoning_effort;
      setEditReasoningEffort(typeof effort === "string" ? effort : "");
      const acpMode = ag.config_json?.acp_permission_mode;
      setEditAcpPermissionMode(typeof acpMode === "string" ? acpMode : "balanced");
      setEditInstructions(ag.system_instructions || "");
      setEditMaxSteps(ag.max_steps || 8);
      setEditDailyBudget(ag.daily_token_budget != null ? String(ag.daily_token_budget) : "");
      setEditIsEnabled(ag.is_enabled);
      void loadProviderModels(pid);
      void loadAgentMemory(ag.id);
      void loadEditAgentPermissions(ag.id);
    } else {
      setMemoryEntries([]);
      setEditAgentPermissions([]);
    }
  }

  async function handleSaveAgentModel(e: FormEvent) {
    e.preventDefault();
    if (!editAgentId || !editModelId.trim()) return;
    onError(null);
    setAgentSavedMsg(null);
    const parsedBudget = editDailyBudget.trim() ? Number(editDailyBudget.trim()) : null;
    try {
      const currentAg = agents.find((a) => a.id === editAgentId);
      const nextConfig = {
        ...(currentAg?.config_json || {}),
        reasoning_effort: editReasoningEffort || null,
        acp_permission_mode: editAcpPermissionMode || "balanced",
      };
      await apiFetch(`/api/v1/projects/${projectId}/agents/${editAgentId}`, {
        method: "PATCH",
        body: JSON.stringify({
          provider_connection_id: editProviderId || null,
          model_id: editModelId.trim(),
          talker_model_id: editTalkerModelId.trim() || null,
          system_instructions: editInstructions,
          max_steps: Number(editMaxSteps) || 8,
          daily_token_budget: parsedBudget && parsedBudget >= 100 ? parsedBudget : null,
          is_enabled: editIsEnabled,
          config_json: nextConfig,
        }),
      });
      setAgentSavedMsg("Configuración guardada en el agente.");
      setWorktreeRefreshTick((n) => n + 1);
      await onRefreshAgents();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar el agente");
    }
  }

  return (
    <div className="flex-1 overflow-y-auto p-4 sm:p-6 grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6 items-start">
      {onOpenOnboarding && (
        <section className="md:col-span-2 rounded-2xl border border-border-subtle bg-surface p-3.5 shadow-xs flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-accent/15 text-accent">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="text-xs font-semibold text-foreground">
                Asistente de configuración inicial
              </p>
              <p className="text-[11px] text-secondary truncate">
                Creá otro proyecto completo con proveedor IA, equipo preset y sala inicial en 3 pasos.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onOpenOnboarding}
            className="rounded-xl border border-border-strong bg-elevated px-3 py-1.5 text-xs font-medium text-foreground hover:bg-surface-hover transition-colors cursor-pointer"
          >
            Asistente inicial
          </button>
        </section>
      )}
      {/* Secretos Cifrados */}
      <section className="rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <KeyRound className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Secretos Cifrados Globales ({secrets.length})</span>
        </h2>
        <form onSubmit={handleCreateSecret} className="space-y-2">
          <input
            aria-label="Nombre del secreto"
            value={secName}
            onChange={(e) => setSecName(e.target.value)}
            placeholder="Nombre (ej: github_pat)"
            className={inputClass}
          />
          <input
            aria-label="Valor secreto"
            type="password"
            value={secValue}
            onChange={(e) => setSecValue(e.target.value)}
            placeholder="Valor secreto (nunca visible tras guardar)"
            className={inputClass}
          />
          <button
            type="submit"
            className="rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            Guardar secreto
          </button>
        </form>
        <ul className="space-y-1.5 text-xs text-secondary">
          {secrets.map((s) => (
            <li
              key={s.id}
              className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-2"
            >
              <span className="font-mono truncate">{s.name}</span>
              <div className="flex items-center gap-2 shrink-0">
                <span className="font-mono text-muted">[CIFRADO]</span>
                <button
                  type="button"
                  aria-label={`Eliminar secreto ${s.name}`}
                  onClick={() => void handleDeleteSecret(s)}
                  className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      </section>

      {/* Proveedores LLM Globales */}
      <section className="rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Cpu className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Proveedores LLM Globales ({providers.length})</span>
        </h2>
        <form onSubmit={handleCreateProvider} className="space-y-2">
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              aria-label="Nombre del proveedor"
              value={provName}
              onChange={(e) => setProvName(e.target.value)}
              placeholder="Nombre (ej: OpenCode CLI Go)"
              className={inputClass}
            />
            <select
              aria-label="Tipo de proveedor"
              value={provType}
              onChange={(e) => {
                const nextType = e.target.value;
                setProvType(nextType);
                if (!editingProvId) {
                  if (
                    (nextType === "opencode_cli" || nextType === "opencode") &&
                    (!provUrl.trim() ||
                      provUrl.trim() === "http://localhost:11434/v1" ||
                      provUrl.trim() === "acp://gemini-cli" ||
                      provUrl.trim() === "acp://antigravity-cli" ||
                      provUrl.trim() === "cli://claude-code" ||
                      provUrl.trim() === "cli://codex")
                  ) {
                    setProvUrl("https://opencode.ai/zen/go/v1");
                  } else if (nextType === "gemini_acp") {
                    setProvUrl("acp://gemini-cli");
                  } else if (nextType === "antigravity_acp") {
                    setProvUrl("acp://antigravity-cli");
                  } else if (nextType === "claude_code_cli") {
                    setProvUrl("cli://claude-code");
                  } else if (nextType === "codex_cli") {
                    setProvUrl("cli://codex");
                  }
                }
              }}
              className="rounded-xl border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground focus:border-accent"
            >
              <option value="antigravity_acp">
                antigravity_acp (Antigravity CLI vía ACP · modelos de agy)
              </option>
              <option value="claude_code_cli">
                claude_code_cli (Claude Code CLI · claude -p stream-json)
              </option>
              <option value="codex_cli">
                codex_cli (OpenAI Codex CLI · codex exec --json)
              </option>
              <option value="opencode_cli">
                opencode_cli (motor CLI nativo · sesiones persistentes)
              </option>
              <option value="gemini_acp">
                gemini_acp (Gemini CLI vía ACP · Google AI Pro / API Key)
              </option>
              <option value="opencode">opencode (API HTTP OpenAI-compatible)</option>
              <option value="openai_compatible">openai_compatible (API HTTP genérica)</option>
            </select>
          </div>
          <input
            aria-label="Base URL del proveedor"
            value={provUrl}
            onChange={(e) => setProvUrl(e.target.value)}
            placeholder={
              provType === "gemini_acp"
                ? "acp://gemini-cli"
                : provType === "antigravity_acp"
                  ? "acp://antigravity-cli"
                  : provType === "claude_code_cli"
                    ? "cli://claude-code"
                    : provType === "codex_cli"
                      ? "cli://codex"
                      : "Base URL (ej: https://opencode.ai/zen/go/v1 o proxy Observability)"
            }
            className={inputClass}
          />
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="text-muted">Presets URL:</span>
            <button
              type="button"
              onClick={() => setProvUrl("https://opencode.ai/zen/go/v1")}
              className="rounded-lg border border-border-strong bg-elevated px-2 py-0.5 text-secondary hover:text-accent cursor-pointer"
            >
              OpenCode Go
            </button>
            <button
              type="button"
              onClick={() => setProvUrl("http://host.docker.internal:4000/v1")}
              className="rounded-lg border border-border-strong bg-elevated px-2 py-0.5 text-secondary hover:text-accent cursor-pointer"
            >
              Observability / Proxy Docker
            </button>
            <button
              type="button"
              onClick={() => setProvUrl("http://localhost:11434/v1")}
              className="rounded-lg border border-border-strong bg-elevated px-2 py-0.5 text-secondary hover:text-accent cursor-pointer"
            >
              Local / Ollama
            </button>
            <button
              type="button"
              disabled={discoveringLocal}
              onClick={() => void handleDiscoverLocalProviders()}
              className="inline-flex items-center gap-1 rounded-lg border border-accent/40 bg-accent/10 px-2 py-0.5 font-medium text-accent hover:bg-accent/20 disabled:opacity-50 cursor-pointer"
            >
              <RefreshCw
                className={`h-3 w-3 ${discoveringLocal ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>{discoveringLocal ? "Detectando..." : "Detectar Ollama / LM Studio"}</span>
            </button>
          </div>
          {localDiscoveryChecked && (
            <div className="rounded-xl border border-border-subtle bg-elevated px-3 py-2 text-[11px] space-y-1.5">
              {localDiscovery.length === 0 ? (
                <span className="text-muted">
                  No se detectaron servidores Ollama (:11434) ni LM Studio (:1234) activos.
                </span>
              ) : (
                localDiscovery.map((item) => {
                  const alreadyAdded = providers.some(
                    (p) => p.base_url.replace(/\/$/, "") === item.base_url.replace(/\/$/, "")
                  );
                  return (
                    <div
                      key={`${item.source}-${item.base_url}`}
                      className="flex flex-wrap items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <span className="font-medium text-foreground">{item.name}</span>{" "}
                        <span className="font-mono text-muted">({item.base_url})</span>{" "}
                        <span className="text-secondary">
                          · {item.models.length} modelo(s)
                        </span>
                      </div>
                      <button
                        type="button"
                        disabled={alreadyAdded}
                        onClick={() => void handleQuickAddDiscoveredProvider(item)}
                        className="rounded-lg bg-accent px-2 py-0.5 text-[11px] font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 cursor-pointer"
                      >
                        {alreadyAdded ? "Ya agregado" : "Agregar"}
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          )}
          {provType === "opencode_cli" && (
            <p className="rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-[11px] text-secondary leading-relaxed">
              <strong className="text-foreground">OpenCode CLI nativo:</strong> ejecuta el motor
              real <code className="font-mono">opencode</code> en el worker con sesiones
              persistentes, <code className="font-mono">/models</code> desde esta Base URL,
              secreto global y <code className="font-mono">--variant</code> según{" "}
              <code className="font-mono">reasoning_effort</code>. Al asignarlo a{" "}
              <code className="font-mono">@coder</code>,{" "}
              <code className="font-mono">@frontend</code> o{" "}
              <code className="font-mono">@backend</code> usa automáticamente su Git worktree
              activo.
            </p>
          )}
          {provType === "antigravity_acp" && (
            <p className="rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-[11px] text-secondary leading-relaxed">
              <strong className="text-foreground">Antigravity CLI vía ACP:</strong> ejecuta{" "}
              <code className="font-mono">agy acp</code> en el worker nativo de Windows usando tu
              sesión ya logueada de <code className="font-mono">agy</code> (Gemini 4, Claude Opus/Sonnet
              5.5, etc.), con sesiones persistentes y worktrees aislados.
            </p>
          )}
          {provType === "gemini_acp" && (
            <p className="rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-[11px] text-secondary leading-relaxed">
              <strong className="text-foreground">Gemini CLI vía ACP:</strong> usa{" "}
              <code className="font-mono">gemini --acp</code> con sesiones persistentes y Git
              worktrees aislados. Para tu plan <strong className="text-foreground">Google AI Pro</strong>,
              iniciá sesión una vez con{" "}
              <code className="font-mono">docker compose exec -it worker gemini</code> (se
              guarda en el volumen <code className="font-mono">ade_gemini_data</code>), o asociá
              opcionalmente una <code className="font-mono">GEMINI_API_KEY</code> en Secretos.
            </p>
          )}
          <select
            aria-label="Credencial del proveedor"
            value={provCredId}
            onChange={(e) => setProvCredId(e.target.value)}
            className={selectClass}
          >
            <option value="">Sin credencial (modelo local)</option>
            {secrets.map((s) => (
              <option key={s.id} value={s.id}>
                Secreto global: {s.name}
              </option>
            ))}
          </select>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="submit"
              className="rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
            >
              {editingProvId ? "Guardar cambios del proveedor" : "Agregar proveedor"}
            </button>
            {editingProvId && (
              <button
                type="button"
                onClick={() => {
                  setEditingProvId(null);
                  setProvName("");
                  setProvType("opencode_cli");
                  setProvUrl("https://opencode.ai/zen/go/v1");
                  setProvCredId("");
                }}
                className="rounded-xl border border-border-strong bg-surface px-3 py-2 text-xs font-medium text-secondary hover:bg-canvas cursor-pointer"
              >
                Cancelar edición
              </button>
            )}
          </div>
        </form>
        <ul className="space-y-1.5 text-xs text-secondary">
          {providers.map((p) => {
            const linkedSecret = secrets.find((s) => s.id === p.credential_id);
            const probe = providerModelProbe[p.id];
            const isCli =
              p.provider_type === "opencode_cli" ||
              p.provider_type === "gemini_acp" ||
              p.provider_type === "antigravity_acp" ||
              p.provider_type === "claude_code_cli" ||
              p.provider_type === "codex_cli";
            return (
              <li
                key={p.id}
                className="rounded-xl border border-border-subtle bg-elevated px-3 py-2 space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-foreground">{p.name}</span>
                      <span
                        className={`rounded-md px-1.5 py-0.5 font-mono text-[10px] ${
                          isCli
                            ? "bg-accent/15 text-accent font-semibold"
                            : "bg-surface text-muted border border-border-subtle"
                        }`}
                      >
                        {p.provider_type === "opencode_cli"
                          ? "opencode_cli · CLI Nativo"
                          : p.provider_type === "gemini_acp"
                            ? "gemini_acp · ACP"
                            : p.provider_type === "antigravity_acp"
                              ? "antigravity_acp · ACP"
                              : p.provider_type === "claude_code_cli"
                                ? "claude_code_cli · CLI"
                                : p.provider_type === "codex_cli"
                                  ? "codex_cli · CLI"
                                  : p.provider_type}
                      </span>
                      {linkedSecret && (
                        <span className="rounded-md border border-border-subtle bg-surface px-1.5 py-0.5 font-mono text-[10px] text-muted">
                          Secreto: {linkedSecret.name}
                        </span>
                      )}
                    </div>
                    <span className="block text-[11px] font-mono text-muted truncate">
                      {p.base_url}
                    </span>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      disabled={probe?.loading}
                      aria-label={`Listar modelos de ${p.name}`}
                      onClick={() => void handleProbeProviderModels(p)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2 py-1 text-[11px] font-medium text-accent hover:bg-canvas disabled:opacity-50 cursor-pointer"
                    >
                      <RefreshCw
                        className={`h-3 w-3 ${probe?.loading ? "animate-spin" : ""}`}
                        aria-hidden="true"
                      />
                      <span>{probe?.loading ? "..." : "/models"}</span>
                    </button>
                    <button
                      type="button"
                      aria-label={`Editar proveedor ${p.name}`}
                      onClick={() => handleStartEditProvider(p)}
                      className="rounded-lg p-1 text-muted hover:text-accent hover:bg-indigo-50 dark:hover:bg-surface transition-colors cursor-pointer"
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Eliminar proveedor ${p.name}`}
                      onClick={() => void handleDeleteProvider(p)}
                      className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
                {probe && !probe.loading && probe.count !== undefined && (
                  <p className="text-[11px] text-emerald-700 dark:text-emerald-300 font-mono">
                    {probe.count} modelo(s) en /models
                    {probe.sample && probe.sample.length > 0
                      ? `: ${probe.sample.join(", ")}${probe.count > probe.sample.length ? "…" : ""}`
                      : ""}
                  </p>
                )}
                {probe && !probe.loading && probe.error && (
                  <p className="text-[11px] text-red-700 dark:text-red-300 break-words">
                    {probe.error}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      {/* Servidores MCP Globales */}
      <section className="rounded-2xl border border-border-subtle border-l-4 border-l-info bg-surface p-4 shadow-xs space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Server className="h-4 w-4 text-info" aria-hidden="true" />
          <span>Servidores MCP Globales ({mcpServers.length})</span>
        </h2>
        <p className="text-[11px] text-muted">
          Se comparten automáticamente entre todos tus proyectos.
        </p>
        <form onSubmit={handleCreateMcp} className="space-y-2">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <input
              aria-label="Slug del servidor MCP"
              value={mcpName}
              onChange={(e) => setMcpName(e.target.value)}
              placeholder="Slug servidor (ej: filesystem)"
              className={inputClass}
            />
            <select
              aria-label="Transporte del servidor MCP"
              value={mcpTransport}
              onChange={(e) => setMcpTransport(e.target.value as "streamable_http" | "stdio")}
              className={selectClass}
            >
              <option value="streamable_http">Streamable HTTP (URL)</option>
              <option value="stdio">Stdio local (npx / uvx / python)</option>
            </select>
          </div>

          {mcpTransport === "streamable_http" ? (
            <>
              <input
                aria-label="URL del servidor MCP"
                value={mcpUrl}
                onChange={(e) => setMcpUrl(e.target.value)}
                placeholder="URL Streamable HTTP (https://...)"
                className={inputClass}
              />
              <select
                aria-label="Token Bearer para servidor MCP"
                value={mcpCredId}
                onChange={(e) => setMcpCredId(e.target.value)}
                className={selectClass}
              >
                <option value="">Sin token Bearer</option>
                {secrets.map((s) => (
                  <option key={s.id} value={s.id}>
                    Token: {s.name}
                  </option>
                ))}
              </select>
            </>
          ) : (
            <div className="space-y-2 rounded-xl border border-border-subtle bg-elevated/50 p-2.5">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <input
                  aria-label="Comando MCP stdio"
                  value={mcpCommand}
                  onChange={(e) => setMcpCommand(e.target.value)}
                  placeholder="Binario (npx, uvx, node, python)"
                  className={inputClass}
                />
                <input
                  aria-label="Argumentos MCP stdio"
                  value={mcpArgs}
                  onChange={(e) => setMcpArgs(e.target.value)}
                  placeholder="Args (ej: -y @modelcontextprotocol/server-filesystem .)"
                  className={`${inputClass} sm:col-span-2`}
                />
              </div>
              <textarea
                rows={2}
                aria-label="Variables de entorno MCP stdio"
                value={mcpEnvText}
                onChange={(e) => setMcpEnvText(e.target.value)}
                placeholder="Variables no sensibles opcionales (una por línea: CLAVE=valor)"
                className={`${inputClass} font-mono text-[11px]`}
              />
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input
                  aria-label="Variable env para secreto Vault"
                  value={mcpSecretEnvKey}
                  onChange={(e) => setMcpSecretEnvKey(e.target.value)}
                  placeholder="Env secreto (ej: NOTION_API_KEY)"
                  className={`${inputClass} font-mono text-[11px]`}
                />
                <select
                  aria-label="Secreto del Vault para MCP stdio"
                  value={mcpSecretCredId}
                  onChange={(e) => setMcpSecretCredId(e.target.value)}
                  className={selectClass}
                >
                  <option value="">Sin secreto del Vault</option>
                  {secrets.map((s) => (
                    <option key={s.id} value={s.id}>
                      Secreto: {s.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          <button
            type="submit"
            className="rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            Registrar MCP
          </button>
        </form>
        <ul className="space-y-1.5 text-xs text-secondary">
          {mcpServers.map((m) => (
            <li
              key={m.id}
              className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-2"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="font-mono font-medium text-foreground">mcp:{m.name}</span>
                  <span className="rounded border border-border-subtle bg-surface px-1.5 py-0.25 font-mono text-[9.5px] uppercase text-muted">
                    {m.transport === "stdio" ? "stdio" : "http"}
                  </span>
                </div>
                <span className="text-muted truncate block font-mono text-[11px]">
                  {m.transport === "stdio"
                    ? `${m.command || ""} ${(m.args_json || []).join(" ")}`.trim()
                    : m.url || ""}
                </span>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  aria-label={`Descubrir herramientas de mcp:${m.name}`}
                  disabled={discoveringMcpId === m.id}
                  onClick={() => void handleDiscoverMcpTools(m)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2 py-1 text-xs font-medium text-accent hover:bg-canvas disabled:opacity-50 cursor-pointer"
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  <span>{discoveringMcpId === m.id ? "..." : "Tools"}</span>
                </button>
                <button
                  type="button"
                  aria-label={`Eliminar servidor MCP ${m.name}`}
                  onClick={() => void handleDeleteMcp(m)}
                  className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </li>
          ))}
        </ul>
      </section>

      {/* Permisos Granulares por Agente */}
      <section className="rounded-2xl border border-border-subtle border-l-4 border-l-success bg-surface p-4 shadow-xs space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Shield className="h-4 w-4 text-success" aria-hidden="true" />
          <span>Permisos Granulares (Deny by Default)</span>
        </h2>
        <form onSubmit={handleGrantPermission} className="space-y-2">
          <select
            aria-label="Agente para permiso"
            value={permAgentId}
            onChange={(e) => {
              setPermAgentId(e.target.value);
              void loadAgentPermissions(e.target.value);
            }}
            className={selectClass}
          >
            <option value="">Seleccioná un agente...</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} (@{a.slug})
              </option>
            ))}
          </select>
          <select
            aria-label="Herramienta del catálogo"
            value={permToolFull}
            onChange={(e) => setPermToolFull(e.target.value)}
            className={selectClass}
          >
            {catalog.map((c) => (
              <option key={c.full_name} value={c.full_name}>
                {c.full_name} [{c.risk_level}]
              </option>
            ))}
            {discoveredMcpTools.map((t) => (
              <option key={t.full_name} value={t.full_name}>
                {t.full_name} [mcp]
              </option>
            ))}
          </select>
          <select
            aria-label="Política de permiso"
            value={permPolicy}
            onChange={(e) =>
              setPermPolicy(e.target.value as "allow_auto" | "require_approval" | "deny")
            }
            className={selectClass}
          >
            <option value="allow_auto">allow_auto</option>
            <option value="require_approval">require_approval</option>
            <option value="deny">deny</option>
          </select>
          <input
            aria-label="Repositorios permitidos"
            value={permRepos}
            onChange={(e) => setPermRepos(e.target.value)}
            placeholder="allowed_repos (ej: bruno/repo-sandbox)"
            className={inputClass}
          />
          <select
            aria-label="Credencial asociada al permiso"
            value={permCredId}
            onChange={(e) => setPermCredId(e.target.value)}
            className={selectClass}
          >
            <option value="">Sin credencial asociada</option>
            {secrets.map((s) => (
              <option key={s.id} value={s.id}>
                Credencial: {s.name}
              </option>
            ))}
          </select>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="submit"
              disabled={!permAgentId}
              className="rounded-xl bg-success px-3.5 py-2 text-xs font-semibold text-white hover:opacity-90 disabled:opacity-40 transition-opacity cursor-pointer"
            >
              Guardar permiso
            </button>
            <button
              type="button"
              disabled={!permAgentId || enablingDefaultTools}
              onClick={() => void handleEnableDefaultTools(permAgentId)}
              className="rounded-xl border border-accent/40 bg-accent/10 px-3.5 py-2 text-xs font-semibold text-accent hover:bg-accent/20 disabled:opacity-40 transition-colors cursor-pointer"
            >
              {enablingDefaultTools
                ? "Habilitando..."
                : "Habilitar pack base (Tasks, Board, Sandbox)"}
            </button>
          </div>
          {savedMsg && (
            <p role="status" className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
              {savedMsg}
            </p>
          )}
        </form>
        {permAgentId && (
          <div className="space-y-1.5 pt-2 border-t border-border-subtle">
            <p className="text-xs font-medium text-muted">
              Permisos activos ({agentPermissions.length})
            </p>
            <ul className="space-y-1 text-xs">
              {agentPermissions.map((perm) => (
                <li
                  key={perm.id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-1.5"
                >
                  <span className="font-mono text-foreground truncate">
                    {perm.tool_name}.{perm.action_name}
                  </span>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="font-mono text-muted">{perm.policy}</span>
                    <button
                      type="button"
                      aria-label={`Revocar permiso ${perm.tool_name}.${perm.action_name}`}
                      onClick={() => void handleDeletePermission(perm)}
                      className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </li>
              ))}
              {agentPermissions.length === 0 && (
                <li className="text-muted">Sin permisos asignados (Deny by default).</li>
              )}
            </ul>
          </div>
        )}
      </section>

      {/* Asignar Proveedor y Modelo Real a un Agente */}
      <section className="md:col-span-2 rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Cpu className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Modelo y Proveedor por Agente</span>
        </h2>
        <form onSubmit={handleSaveAgentModel} className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <select
            aria-label="Agente a configurar"
            value={editAgentId}
            onChange={(e) => handleSelectAgentToEdit(e.target.value)}
            className={selectClass}
          >
            <option value="">Seleccioná un agente...</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} (@{a.slug}) · actual: {a.model_id}
              </option>
            ))}
          </select>

          <div className="flex gap-2">
            <select
              aria-label="Proveedor del agente"
              value={editProviderId}
              onChange={(e) => {
                const pid = e.target.value;
                setEditProviderId(pid);
                void loadProviderModels(pid);
              }}
              className={selectClass}
            >
              <option value="">Sin proveedor (usa Mock local)</option>
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.provider_type})
                </option>
              ))}
            </select>
            {editProviderId && (
              <button
                type="button"
                onClick={() => void loadProviderModels(editProviderId)}
                disabled={loadingModels}
                className="rounded-xl border border-border-strong bg-elevated px-3 py-2 text-xs font-medium text-accent hover:bg-canvas disabled:opacity-50 cursor-pointer shrink-0"
              >
                {loadingModels ? "..." : "Listar"}
              </button>
            )}
          </div>

          {providerModels.length > 0 ? (
            <select
              aria-label="Seleccionar modelo del proveedor"
              value={providerModels.some((m) => m.id === editModelId) ? editModelId : "__custom__"}
              onChange={(e) => {
                if (e.target.value !== "__custom__") {
                  setEditModelId(e.target.value);
                }
              }}
              className={selectClass}
            >
              <option value="__custom__">
                Seleccioná un modelo ({providerModels.length} disponibles)...
              </option>
              {providerModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.id}
                </option>
              ))}
            </select>
          ) : (
            <input
              aria-label="Identificador de modelo"
              value={editModelId}
              onChange={(e) => setEditModelId(e.target.value)}
              placeholder="model_id (ej: deepseek-v4.1-flash, llama3.2)"
              className={inputClass}
            />
          )}

          {providerModels.length > 0 ? (
            <select
              aria-label="Modelo Talker opcional"
              value={editTalkerModelId}
              onChange={(e) => setEditTalkerModelId(e.target.value)}
              className={selectClass}
            >
              <option value="">talker_model_id opcional (mismo modelo)</option>
              {providerModels.map((m) => (
                <option key={m.id} value={m.id}>
                  Talker: {m.id}
                </option>
              ))}
            </select>
          ) : (
            <input
              aria-label="Modelo Talker opcional"
              value={editTalkerModelId}
              onChange={(e) => setEditTalkerModelId(e.target.value)}
              placeholder="talker_model_id opcional"
              className={inputClass}
            />
          )}

          <select
            aria-label="Reasoning effort (variant)"
            value={editReasoningEffort}
            onChange={(e) => setEditReasoningEffort(e.target.value)}
            className={selectClass}
          >
            <option value="">Reasoning effort: por defecto</option>
            <option value="minimal">Reasoning effort: minimal</option>
            <option value="low">Reasoning effort: low</option>
            <option value="medium">Reasoning effort: medium</option>
            <option value="high">Reasoning effort: high</option>
          </select>

          {["gemini_acp", "antigravity_acp"].includes(
            providers.find((p) => p.id === editProviderId)?.provider_type ?? ""
          ) && (
            <div className="md:col-span-2 rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-[11px] text-secondary space-y-2">
              <p>
                <strong className="text-foreground">Motor ACP activo:</strong> las
                sesiones se persisten por conversación y los permisos de herramientas se
                evalúan según la política ACP elegida.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <label
                  htmlFor="settings-acp-permission-mode"
                  className="text-xs font-medium text-foreground"
                >
                  Política de permisos ACP:
                </label>
                <select
                  id="settings-acp-permission-mode"
                  aria-label="Política de permisos ACP"
                  value={editAcpPermissionMode}
                  onChange={(e) => setEditAcpPermissionMode(e.target.value)}
                  className="rounded-xl border border-border-strong bg-input px-2.5 py-1 text-xs text-foreground focus:border-accent"
                >
                  <option value="balanced">Balanceado (auto-aprueba lecturas/worktree)</option>
                  <option value="strict">Estricto (pide aprobación para editar y ejecutar)</option>
                  <option value="auto">Automático (solo bloquea comandos críticos)</option>
                </select>
              </div>
            </div>
          )}

          {providers.find((p) => p.id === editProviderId)?.provider_type === "opencode_cli" && (
            <div className="md:col-span-2 rounded-xl border border-accent/30 bg-accent/5 px-3 py-2 text-[11px] text-secondary">
              <strong className="text-foreground">Motor opencode_cli activo:</strong> las sesiones
              se persisten por conversación (con delta prompts),{" "}
              <code className="font-mono">reasoning_effort</code> se propaga como{" "}
              <code className="font-mono">--variant</code> y los agentes{" "}
              <code className="font-mono">@coder</code>,{" "}
              <code className="font-mono">@frontend</code> y{" "}
              <code className="font-mono">@backend</code> trabajan automáticamente sobre su{" "}
              <code className="font-mono">AgentWorktree</code> activo si hay un repositorio Git
              anclado.
            </div>
          )}

          <div className="md:col-span-2 space-y-1.5">
            {agentPresets.length > 0 && (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label htmlFor="settings-skill-preset" className="text-xs text-muted">
                  Instrucciones del sistema (editable)
                </label>
                <select
                  id="settings-skill-preset"
                  aria-label="Cargar plantilla SKILL.md en instrucciones"
                  value=""
                  onChange={(e) => {
                    const preset = agentPresets.find((p) => p.slug === e.target.value);
                    if (preset) {
                      setEditInstructions(preset.system_instructions);
                    }
                  }}
                  className="rounded-xl border border-border-strong bg-input px-2.5 py-1 text-xs text-foreground focus:border-accent"
                >
                  <option value="">Cargar plantilla SKILL.md...</option>
                  {agentPresets.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      @{p.slug} — {p.name} ({p.skill_filename})
                    </option>
                  ))}
                </select>
              </div>
            )}
            <textarea
              aria-label="Instrucciones del sistema"
              value={editInstructions}
              onChange={(e) => setEditInstructions(e.target.value)}
              rows={4}
              placeholder="System instructions del agente..."
              className={inputClass}
            />
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor="edit-max-steps" className="text-xs text-muted">
              Máximo de pasos por corrida (1-50)
            </label>
            <input
              id="edit-max-steps"
              type="number"
              min={1}
              max={50}
              value={editMaxSteps}
              onChange={(e) => setEditMaxSteps(Number(e.target.value))}
              className={inputClass}
            />
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor="edit-daily-budget" className="text-xs text-muted">
              Presupuesto diario de tokens (vacío = sin límite)
            </label>
            <input
              id="edit-daily-budget"
              type="number"
              min={100}
              value={editDailyBudget}
              onChange={(e) => setEditDailyBudget(e.target.value)}
              placeholder="Ej: 50000"
              className={inputClass}
            />
          </div>

          <label className="md:col-span-2 flex items-center gap-2 text-xs text-secondary cursor-pointer">
            <input
              type="checkbox"
              checked={editIsEnabled}
              onChange={(e) => setEditIsEnabled(e.target.checked)}
            />
            <span>Agente habilitado (puede recibir turnos y delegaciones)</span>
          </label>

          <div className="md:col-span-2 flex items-center gap-3">
            <button
              type="submit"
              disabled={!editAgentId || !editModelId.trim()}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
            >
              Guardar configuración del agente
            </button>
            {agentSavedMsg && (
              <p role="status" className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
                {agentSavedMsg}
              </p>
            )}
          </div>
        </form>

        {editAgentId && (
          <AgentToolsChecklist
            projectId={projectId}
            agentId={editAgentId}
            agentSlug={agents.find((a) => a.id === editAgentId)?.slug || "agente"}
            catalog={catalog}
            discoveredMcpTools={discoveredMcpTools}
            currentPermissions={editAgentPermissions}
            onSaved={async () => {
              await loadEditAgentPermissions(editAgentId);
              if (permAgentId === editAgentId) {
                await loadAgentPermissions(permAgentId);
              }
            }}
            onError={onError}
          />
        )}

        {editAgentId && (
          <div className="pt-4 border-t border-border-subtle space-y-3">
            <h3 className="flex items-center gap-2 text-xs font-semibold text-foreground">
              <Brain className="h-4 w-4 text-accent" aria-hidden="true" />
              <span>Memoria Privada del Agente ({memoryEntries.length})</span>
            </h3>
            <form onSubmit={handleUpsertMemory} className="grid grid-cols-1 md:grid-cols-3 gap-2">
              <input
                aria-label="Clave de memoria"
                value={memKey}
                onChange={(e) => setMemKey(e.target.value)}
                placeholder="Clave (ej: estilo, convenciones)"
                className={inputClass}
              />
              <input
                aria-label="Contenido de memoria"
                value={memContent}
                onChange={(e) => setMemContent(e.target.value)}
                placeholder="Regla o dato privado acotado..."
                className={inputClass}
              />
              <button
                type="submit"
                disabled={!memKey.trim() || !memContent.trim()}
                className="rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
              >
                Guardar memoria
              </button>
            </form>
            <ul className="space-y-1.5 text-xs">
              {memoryEntries.map((entry) => (
                <li
                  key={entry.id}
                  className="flex items-start justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-2"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-semibold text-foreground">{entry.key}:</span>
                      {entry.status === "pending" && (
                        <span className="rounded-full border border-amber-300 bg-amber-100/80 dark:border-amber-500/40 dark:bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-medium text-amber-800 dark:text-amber-200">
                          Pendiente
                        </span>
                      )}
                    </div>
                    <span className="text-secondary whitespace-pre-wrap">{entry.content}</span>
                  </div>
                  <button
                    type="button"
                    aria-label={`Eliminar memoria ${entry.key}`}
                    onClick={() => void handleDeleteMemory(entry.key)}
                    className="rounded-lg p-1 text-muted hover:text-danger hover:bg-red-50 transition-colors cursor-pointer shrink-0"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </li>
              ))}
              {memoryEntries.length === 0 && (
                <li className="text-muted">Sin entradas de memoria privada para este agente.</li>
              )}
            </ul>
          </div>
        )}
      </section>

      <GitAndHandoffsSection
        projectId={projectId}
        agents={agents}
        secrets={secrets}
        refreshTrigger={worktreeRefreshTick}
        onError={onError}
      />

      <SkillsSection projectId={projectId} agents={agents} onError={onError} />

      <section className="rounded-2xl border border-border-subtle bg-surface p-5 space-y-3 shadow-xs">
        <div className="flex items-center gap-2">
          <Brain className="h-4 w-4 text-accent" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-foreground">
            Tono y Personalidad del Equipo
          </h3>
        </div>
        <p className="text-xs text-muted">
          Define cómo hablan los agentes del proyecto en el chat (se mantiene estable para
          preservar el Prompt Cache).
        </p>
        <div className="grid gap-2 sm:grid-cols-3">
          {(
            [
              {
                id: "warm",
                title: "Cercano / Natural",
                desc: "Compañero de equipo real: cálido, claro y buena onda sin sonar robótico.",
              },
              {
                id: "direct",
                title: "Directo / Técnico",
                desc: "Al grano y conciso: decisiones y respuestas cortas sin rodeos.",
              },
              {
                id: "detailed",
                title: "Detallado",
                desc: "Cercano pero completo: incluye tradeoffs, contexto y paso a paso.",
              },
            ] as const
          ).map((opt) => {
            const active = responseStyle === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                disabled={savingStyle}
                onClick={() => void handleSaveResponseStyle(opt.id)}
                className={`text-left rounded-xl border p-3 transition-colors cursor-pointer disabled:opacity-50 ${
                  active
                    ? "border-accent bg-accent/10 text-foreground"
                    : "border-border-subtle bg-elevated/60 text-secondary hover:border-border-strong"
                }`}
              >
                <p className="text-xs font-semibold">{opt.title}</p>
                <p className="mt-0.5 text-[11px] text-muted leading-snug">{opt.desc}</p>
              </button>
            );
          })}
        </div>
        {styleSavedMsg && (
          <p role="status" className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
            {styleSavedMsg}
          </p>
        )}
      </section>

      <section className="rounded-2xl border border-border-subtle bg-surface p-5 space-y-3 shadow-xs">
        <div className="flex items-center gap-2">
          <Cpu className="h-4 w-4 text-accent" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-foreground">
            Director de turnos (Diálogo fluido entre agentes)
          </h3>
        </div>
        <p className="text-xs text-muted">
          Elegí un modelo rápido y económico para decidir qué compañero sigue hablando cuando los
          agentes conversan de forma natural sin arrobarse explícitamente. Si lo dejás vacío, usa el
          modelo del último agente que habló.
        </p>
        <form onSubmit={handleSaveTurnDirector} className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <label className="block text-[11px] font-medium text-secondary">
              Proveedor del Director
            </label>
            <select
              aria-label="Proveedor del Director de turnos"
              value={directorProviderId}
              onChange={(e) => setDirectorProviderId(e.target.value)}
              className={selectClass}
            >
              <option value="">Automático (mismo proveedor del agente)</option>
              {providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.provider_type})
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1">
            <label className="block text-[11px] font-medium text-secondary">
              Modelo rápido del Director
            </label>
            <input
              aria-label="Modelo del Director de turnos"
              list="turn-director-models"
              value={directorModelId}
              onChange={(e) => setDirectorModelId(e.target.value)}
              placeholder={
                loadingDirectorModels
                  ? "Cargando modelos..."
                  : "Ej: gemini-2.5-flash-lite, gpt-4o-mini..."
              }
              className={inputClass}
            />
            <datalist id="turn-director-models">
              {directorModels.map((m) => (
                <option key={m.id} value={m.id} />
              ))}
            </datalist>
          </div>

          <div className="sm:col-span-2 flex flex-wrap items-center gap-3">
            <button
              type="submit"
              disabled={savingDirector}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-40 transition-colors cursor-pointer"
            >
              {savingDirector ? "Guardando..." : "Guardar Director de turnos"}
            </button>
            {directorSavedMsg && (
              <span className="text-xs text-emerald-700 dark:text-emerald-300 font-medium">
                {directorSavedMsg}
              </span>
            )}
          </div>
        </form>
      </section>

      {/* Canales Externos (Discord & Telegram) */}
      <ChannelsBridgeSection
        projectId={projectId}
        secrets={secrets}
        onError={onError}
      />

      {/* Recomendación de Modelos por Rol (OpenCode Go) */}
      <section className="md:col-span-2 rounded-2xl border border-border-subtle border-l-4 border-l-info bg-surface p-4 shadow-xs space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Cpu className="h-4 w-4 text-info" aria-hidden="true" />
            <span>Recomendación de Modelos por Rol (OpenCode Go)</span>
          </h2>
          <span className="text-[11px] text-muted">
            Sugerencia: modelo medio/bajo como principal y costo bajo como Talker
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse">
            <thead>
              <tr className="border-b border-border-subtle text-muted">
                <th className="py-2 pr-3 font-medium">Rol</th>
                <th className="py-2 pr-3 font-medium">Costo medio / bajo</th>
                <th className="py-2 pr-3 font-medium">Costo bajo (Talker / rápido)</th>
                <th className="py-2 pr-3 font-medium">Enfoque</th>
                <th className="py-2 text-right font-medium">Acción</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border-subtle">
              {OPENCODE_GO_ROLE_RECOMMENDATIONS.map((rec) => (
                <tr key={rec.slug} className="hover:bg-elevated/60 transition-colors">
                  <td className="py-2 pr-3 font-semibold text-foreground whitespace-nowrap">
                    {rec.role}{" "}
                    <span className="font-mono text-[11px] font-normal text-muted">
                      (@{rec.slug})
                    </span>
                  </td>
                  <td className="py-2 pr-3 font-mono text-accent whitespace-nowrap">
                    {rec.mediumLow}
                  </td>
                  <td className="py-2 pr-3 font-mono text-emerald-700 dark:text-emerald-300 whitespace-nowrap">
                    {rec.low}
                  </td>
                  <td className="py-2 pr-3 text-muted">{rec.note}</td>
                  <td className="py-2 text-right whitespace-nowrap">
                    <button
                      type="button"
                      disabled={!editAgentId}
                      title={
                        editAgentId
                          ? "Carga estos modelos en el formulario de arriba (Recordá guardar)"
                          : "Seleccioná primero un agente arriba para aplicar"
                      }
                      onClick={() => {
                        setEditModelId(rec.mediumLow);
                        setEditTalkerModelId(rec.low);
                        setAgentSavedMsg(
                          `Cargado ${rec.mediumLow} + Talker ${rec.low}. Hacé clic en "Guardar configuración del agente".`
                        );
                      }}
                      className="rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-canvas disabled:opacity-40 transition-colors cursor-pointer"
                    >
                      Aplicar
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
