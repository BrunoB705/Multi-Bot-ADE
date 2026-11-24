"use client";

import { Cpu, KeyRound, Server, Shield } from "lucide-react";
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

const inputClass =
  "w-full rounded-lg border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";
const selectClass =
  "w-full rounded-lg border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground focus:border-accent";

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
    <div className="flex-1 overflow-y-auto p-4 sm:p-6 grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-6">
      {/* Secretos Cifrados */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 space-y-3">
        <h2 className="flex items-center gap-2 font-mono text-sm font-semibold text-foreground">
          <KeyRound className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Secretos Cifrados ({secrets.length})</span>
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
            className="rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            Guardar secreto
          </button>
        </form>
        <ul className="space-y-1.5 text-xs text-secondary">
          {secrets.map((s) => (
            <li
              key={s.id}
              className="flex justify-between rounded-lg border border-border-subtle bg-input px-3 py-2"
            >
              <span className="font-mono">{s.name}</span>
              <span className="font-mono text-muted">[CIFRADO]</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Proveedores LLM */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 space-y-3">
        <h2 className="flex items-center gap-2 font-mono text-sm font-semibold text-foreground">
          <Cpu className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Proveedores LLM ({providers.length})</span>
        </h2>
        <form onSubmit={handleCreateProvider} className="space-y-2">
          <div className="flex flex-col sm:flex-row gap-2">
            <input
              aria-label="Nombre del proveedor"
              value={provName}
              onChange={(e) => setProvName(e.target.value)}
              placeholder="Nombre (ej: OpenCode Local)"
              className={inputClass}
            />
            <select
              aria-label="Tipo de proveedor"
              value={provType}
              onChange={(e) => setProvType(e.target.value)}
              className="rounded-lg border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground focus:border-accent"
            >
              <option value="opencode">opencode</option>
              <option value="openai_compatible">openai_compatible</option>
            </select>
          </div>
          <input
            aria-label="Base URL del proveedor"
            value={provUrl}
            onChange={(e) => setProvUrl(e.target.value)}
            placeholder="Base URL (OpenAI-compatible)"
            className={inputClass}
          />
          <select
            aria-label="Credencial del proveedor"
            value={provCredId}
            onChange={(e) => setProvCredId(e.target.value)}
            className={selectClass}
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
            className="rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            Agregar proveedor
          </button>
        </form>
        <ul className="space-y-1.5 text-xs text-secondary">
          {providers.map((p) => (
            <li
              key={p.id}
              className="rounded-lg border border-border-subtle bg-input px-3 py-2"
            >
              <span className="font-medium text-foreground">{p.name}</span>{" "}
              <span className="font-mono text-muted">({p.provider_type})</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Servidores MCP */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 space-y-3">
        <h2 className="flex items-center gap-2 font-mono text-sm font-semibold text-foreground">
          <Server className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Servidores MCP ({mcpServers.length})</span>
        </h2>
        <form onSubmit={handleCreateMcp} className="space-y-2">
          <input
            aria-label="Slug del servidor MCP"
            value={mcpName}
            onChange={(e) => setMcpName(e.target.value)}
            placeholder="Slug servidor (ej: docs)"
            className={inputClass}
          />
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
          <button
            type="submit"
            className="rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            Registrar MCP
          </button>
        </form>
        <ul className="space-y-1.5 text-xs text-secondary">
          {mcpServers.map((m) => (
            <li
              key={m.id}
              className="flex items-center justify-between gap-2 rounded-lg border border-border-subtle bg-input px-3 py-2"
            >
              <span className="font-mono font-medium text-foreground">mcp:{m.name}</span>
              <span className="text-muted truncate">{m.url}</span>
            </li>
          ))}
        </ul>
      </section>

      {/* Permisos Granulares por Agente */}
      <section className="rounded-xl border border-border-subtle bg-surface p-4 space-y-3">
        <h2 className="flex items-center gap-2 font-mono text-sm font-semibold text-foreground">
          <Shield className="h-4 w-4 text-success" aria-hidden="true" />
          <span>Permisos Granulares (Deny by Default)</span>
        </h2>
        <form onSubmit={handleGrantPermission} className="space-y-2">
          <select
            aria-label="Agente para permiso"
            value={permAgentId}
            onChange={(e) => setPermAgentId(e.target.value)}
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
          <button
            type="submit"
            disabled={!permAgentId}
            className="rounded-lg bg-success px-3.5 py-2 text-xs font-semibold text-accent-foreground disabled:opacity-40 transition-colors cursor-pointer"
          >
            Guardar permiso
          </button>
          {savedMsg && (
            <p role="status" className="text-xs text-emerald-300">
              {savedMsg}
            </p>
          )}
        </form>
      </section>
    </div>
  );
}
