"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  AgentProfile,
  apiFetch,
  McpServerItem,
  ProviderItem,
  SecretItem,
  ToolCatalogItem,
} from "@/lib/api";

interface SettingsPanelProps {
  projectId: string;
  agents: AgentProfile[];
  onError: (msg: string | null) => void;
}

export function SettingsPanel({ projectId, agents, onError }: SettingsPanelProps) {
  const [secrets, setSecrets] = useState<SecretItem[]>([]);
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerItem[]>([]);
  const [catalog, setCatalog] = useState<ToolCatalogItem[]>([]);

  const [secName, setSecName] = useState("");
  const [secValue, setSecValue] = useState("");

  const [provName, setProvName] = useState("");
  const [provType, setProvType] = useState("opencode");
  const [provUrl, setProvUrl] = useState("http://localhost:11434/v1");
  const [provCredId, setProvCredId] = useState("");

  const [mcpName, setMcpName] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpCredId, setMcpCredId] = useState("");

  const [permAgentId, setPermAgentId] = useState("");
  const [permToolFull, setPermToolFull] = useState("github.get_issue");
  const [permPolicy, setPermPolicy] = useState<"allow_auto" | "require_approval" | "deny">(
    "allow_auto"
  );
  const [permRepos, setPermRepos] = useState("");
  const [permCredId, setPermCredId] = useState("");
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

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

  async function handleCreateProvider(e: FormEvent) {
    e.preventDefault();
    if (!provName.trim() || !provUrl.trim()) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/providers`, {
        method: "POST",
        body: JSON.stringify({
          name: provName.trim(),
          provider_type: provType,
          base_url: provUrl.trim(),
          credential_id: provCredId || null,
        }),
      });
      setProvName("");
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el proveedor");
    }
  }

  async function handleCreateMcp(e: FormEvent) {
    e.preventDefault();
    if (!mcpName.trim() || !mcpUrl.trim()) return;
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/mcp-servers`, {
        method: "POST",
        body: JSON.stringify({
          name: mcpName.trim().toLowerCase(),
          transport: "streamable_http",
          url: mcpUrl.trim(),
          credential_id: mcpCredId || null,
        }),
      });
      setMcpName("");
      setMcpUrl("");
      await loadSettings();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo registrar el servidor MCP");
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
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo guardar el permiso");
    }
  }

  return (
    <div className="flex-1 overflow-y-auto p-6 grid grid-cols-2 gap-6">
      {/* Secretos Cifrados */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Secretos Cifrados ({secrets.length})
        </h2>
        <form onSubmit={handleCreateSecret} className="space-y-2">
          <input
            value={secName}
            onChange={(e) => setSecName(e.target.value)}
            placeholder="Nombre (ej: github_pat)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <input
            type="password"
            value={secValue}
            onChange={(e) => setSecValue(e.target.value)}
            placeholder="Valor secreto (nunca visible tras guardar)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <button
            type="submit"
            className="rounded bg-sky-500 px-3 py-1.5 text-xs font-medium text-slate-950"
          >
            Guardar secreto
          </button>
        </form>
        <ul className="space-y-1 text-xs text-slate-300">
          {secrets.map((s) => (
            <li key={s.id} className="flex justify-between rounded bg-slate-950/70 px-2.5 py-1.5">
              <span>{s.name}</span>
              <span className="text-slate-500">[CIFRADO]</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Proveedores LLM */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Proveedores LLM ({providers.length})
        </h2>
        <form onSubmit={handleCreateProvider} className="space-y-2">
          <div className="flex gap-2">
            <input
              value={provName}
              onChange={(e) => setProvName(e.target.value)}
              placeholder="Nombre (ej: OpenCode Local)"
              className="flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
            />
            <select
              value={provType}
              onChange={(e) => setProvType(e.target.value)}
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
            >
              <option value="opencode">opencode</option>
              <option value="openai_compatible">openai_compatible</option>
            </select>
          </div>
          <input
            value={provUrl}
            onChange={(e) => setProvUrl(e.target.value)}
            placeholder="Base URL (OpenAI-compatible)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <select
            value={provCredId}
            onChange={(e) => setProvCredId(e.target.value)}
            className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
          >
            <option value="">Sin credencial (modelo local)</option>
            {secrets.map((s) => (
              <option key={s.id} value={s.id}>
                Secreto: {s.name}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className="rounded bg-sky-500 px-3 py-1.5 text-xs font-medium text-slate-950"
          >
            Agregar proveedor
          </button>
        </form>
        <ul className="space-y-1 text-xs text-slate-300">
          {providers.map((p) => (
            <li key={p.id} className="rounded bg-slate-950/70 px-2.5 py-1.5">
              <span className="font-medium">{p.name}</span>{" "}
              <span className="text-slate-400">({p.provider_type})</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Servidores MCP */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Servidores MCP ({mcpServers.length})
        </h2>
        <form onSubmit={handleCreateMcp} className="space-y-2">
          <input
            value={mcpName}
            onChange={(e) => setMcpName(e.target.value)}
            placeholder="Slug servidor (ej: docs)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <input
            value={mcpUrl}
            onChange={(e) => setMcpUrl(e.target.value)}
            placeholder="URL Streamable HTTP (https://...)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <select
            value={mcpCredId}
            onChange={(e) => setMcpCredId(e.target.value)}
            className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
          >
            <option value="">Sin token Bearer</option>
            {secrets.map((s) => (
              <option key={s.id} value={s.id}>
                Token: {s.name}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className="rounded bg-sky-500 px-3 py-1.5 text-xs font-medium text-slate-950"
          >
            Registrar MCP
          </button>
        </form>
        <ul className="space-y-1 text-xs text-slate-300">
          {mcpServers.map((m) => (
            <li key={m.id} className="rounded bg-slate-950/70 px-2.5 py-1.5">
              <span className="font-medium">mcp:{m.name}</span>{" "}
              <span className="text-slate-400 truncate">{m.url}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Permisos Granulares por Agente */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Permisos Granulares (Deny by Default)
        </h2>
        <form onSubmit={handleGrantPermission} className="space-y-2">
          <select
            value={permAgentId}
            onChange={(e) => setPermAgentId(e.target.value)}
            className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
          >
            <option value="">Seleccioná un agente...</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} (@{a.slug})
              </option>
            ))}
          </select>
          <select
            value={permToolFull}
            onChange={(e) => setPermToolFull(e.target.value)}
            className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
          >
            {catalog.map((c) => (
              <option key={c.full_name} value={c.full_name}>
                {c.full_name} [{c.risk_level}]
              </option>
            ))}
          </select>
          <select
            value={permPolicy}
            onChange={(e) =>
              setPermPolicy(e.target.value as "allow_auto" | "require_approval" | "deny")
            }
            className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
          >
            <option value="allow_auto">allow_auto</option>
            <option value="require_approval">require_approval</option>
            <option value="deny">deny</option>
          </select>
          <input
            value={permRepos}
            onChange={(e) => setPermRepos(e.target.value)}
            placeholder="allowed_repos (ej: bruno/repo-sandbox)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs"
          />
          <select
            value={permCredId}
            onChange={(e) => setPermCredId(e.target.value)}
            className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs"
          >
            <option value="">Sin credencial asociada</option>
            {secrets.map((s) => (
              <option key={s.id} value={s.id}>
                Credencial: {s.name}
              </option>
            ))}
          </select>
          <button
            type="submit"
            disabled={!permAgentId}
            className="rounded bg-emerald-500 px-3 py-1.5 text-xs font-medium text-slate-950 disabled:opacity-40"
          >
            Guardar permiso
          </button>
          {savedMsg && <p className="text-xs text-emerald-300">{savedMsg}</p>}
        </form>
      </section>
    </div>
  );
}
