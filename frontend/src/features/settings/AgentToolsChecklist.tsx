"use client";

import { CheckSquare, RotateCcw, Search, Sparkles, Wrench } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  apiFetch,
  DiscoveredMcpTool,
  ToolCatalogItem,
  ToolPermissionItem,
} from "@/lib/api";

type ActivePolicy = "allow_auto" | "require_approval";

interface UnifiedTool {
  tool_name: string;
  action_name: string;
  full_name: string;
  description: string;
  risk_level: string;
  mcp_input_schema?: Record<string, unknown>;
}

interface AgentToolsChecklistProps {
  projectId: string;
  agentId: string;
  agentSlug: string;
  catalog: ToolCatalogItem[];
  discoveredMcpTools: DiscoveredMcpTool[];
  currentPermissions: ToolPermissionItem[];
  onSaved: () => Promise<void>;
  onError: (msg: string | null) => void;
}

const RISK_BADGE: Record<string, string> = {
  low: "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-500/35 dark:bg-emerald-500/15 dark:text-emerald-300",
  medium:
    "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-500/35 dark:bg-amber-500/15 dark:text-amber-300",
  high: "border-orange-200 bg-orange-50 text-orange-800 dark:border-orange-500/35 dark:bg-orange-500/15 dark:text-orange-300",
  critical:
    "border-red-200 bg-red-50 text-red-800 dark:border-red-500/35 dark:bg-red-500/15 dark:text-red-300",
  mcp: "border-cyan-200 bg-cyan-50 text-cyan-800 dark:border-cyan-500/35 dark:bg-cyan-500/15 dark:text-cyan-300",
};

function defaultPolicyForRisk(riskLevel: string): ActivePolicy {
  return riskLevel === "low" ? "allow_auto" : "require_approval";
}

function buildInitialDraft(perms: ToolPermissionItem[]): Record<string, ActivePolicy> {
  const next: Record<string, ActivePolicy> = {};
  for (const p of perms) {
    if (p.policy === "allow_auto" || p.policy === "require_approval") {
      next[`${p.tool_name}.${p.action_name}`] = p.policy;
    }
  }
  return next;
}

export function AgentToolsChecklist({
  projectId,
  agentId,
  agentSlug,
  catalog,
  discoveredMcpTools,
  currentPermissions,
  onSaved,
  onError,
}: AgentToolsChecklistProps) {
  const [draft, setDraft] = useState<Record<string, ActivePolicy>>(() =>
    buildInitialDraft(currentPermissions)
  );
  const [filterText, setFilterText] = useState("");
  const [saving, setSaving] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    setDraft(buildInitialDraft(currentPermissions));
    setStatusMsg(null);
  }, [agentId, currentPermissions]);

  const allTools = useMemo<UnifiedTool[]>(() => {
    const map = new Map<string, UnifiedTool>();
    for (const item of catalog) {
      map.set(item.full_name, {
        tool_name: item.tool_name,
        action_name: item.action_name,
        full_name: item.full_name,
        description: item.description,
        risk_level: item.risk_level,
      });
    }
    for (const mcp of discoveredMcpTools) {
      if (!map.has(mcp.full_name)) {
        map.set(mcp.full_name, {
          tool_name: mcp.tool_name,
          action_name: mcp.action_name,
          full_name: mcp.full_name,
          description: mcp.description || "Herramienta MCP descubierta",
          risk_level: "mcp",
          mcp_input_schema: mcp.input_schema,
        });
      }
    }
    return Array.from(map.values());
  }, [catalog, discoveredMcpTools]);

  const toolsByFullName = useMemo(
    () => Object.fromEntries(allTools.map((t) => [t.full_name, t])),
    [allTools]
  );

  const permsByFullName = useMemo(
    () =>
      Object.fromEntries(
        currentPermissions.map((p) => [`${p.tool_name}.${p.action_name}`, p])
      ),
    [currentPermissions]
  );

  const groupedTools = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    const groups = new Map<string, UnifiedTool[]>();
    for (const tool of allTools) {
      if (
        q &&
        !tool.full_name.toLowerCase().includes(q) &&
        !tool.description.toLowerCase().includes(q) &&
        !tool.risk_level.toLowerCase().includes(q)
      ) {
        continue;
      }
      const list = groups.get(tool.tool_name) ?? [];
      list.push(tool);
      groups.set(tool.tool_name, list);
    }
    return Array.from(groups.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [allTools, filterText]);

  const diff = useMemo(() => {
    const initial = buildInitialDraft(currentPermissions);
    const toUpsert: Array<{ fullName: string; policy: ActivePolicy }> = [];
    const toDelete: ToolPermissionItem[] = [];

    for (const [fullName, policy] of Object.entries(draft)) {
      if (initial[fullName] !== policy) {
        toUpsert.push({ fullName, policy });
      }
    }

    for (const perm of currentPermissions) {
      const fullName = `${perm.tool_name}.${perm.action_name}`;
      if ((perm.policy === "allow_auto" || perm.policy === "require_approval") && !draft[fullName]) {
        toDelete.push(perm);
      }
    }

    return { toUpsert, toDelete, total: toUpsert.length + toDelete.length };
  }, [draft, currentPermissions]);

  function toggleTool(tool: UnifiedTool) {
    setStatusMsg(null);
    setDraft((prev) => {
      const next = { ...prev };
      if (next[tool.full_name]) {
        delete next[tool.full_name];
      } else {
        next[tool.full_name] = defaultPolicyForRisk(tool.risk_level);
      }
      return next;
    });
  }

  function changePolicy(fullName: string, policy: ActivePolicy) {
    setStatusMsg(null);
    setDraft((prev) => ({ ...prev, [fullName]: policy }));
  }

  function toggleGroup(tools: UnifiedTool[]) {
    setStatusMsg(null);
    const allChecked = tools.every((t) => Boolean(draft[t.full_name]));
    setDraft((prev) => {
      const next = { ...prev };
      if (allChecked) {
        for (const t of tools) {
          delete next[t.full_name];
        }
      } else {
        for (const t of tools) {
          if (!next[t.full_name]) {
            next[t.full_name] = defaultPolicyForRisk(t.risk_level);
          }
        }
      }
      return next;
    });
  }

  function applyPreset(
    preset: "readonly" | "researcher" | "implementer" | "coordinator" | "monitor" | "clear"
  ) {
    setStatusMsg(null);
    if (preset === "clear") {
      setDraft({});
      return;
    }
    const next: Record<string, ActivePolicy> = {};
    if (preset === "readonly") {
      for (const t of allTools) {
        if (t.risk_level === "low") {
          next[t.full_name] = "allow_auto";
        }
      }
    } else if (preset === "researcher") {
      const target: Record<string, ActivePolicy> = {
        "sandbox.read_file": "allow_auto",
        "sandbox.list_files": "allow_auto",
        "sandbox.search_text": "allow_auto",
        "sandbox.write_report": "allow_auto",
        "conversation.search_messages": "allow_auto",
        "board.list_notes": "allow_auto",
        "board.post_note": "allow_auto",
        "task.list": "allow_auto",
        "memory.propose_fact": "allow_auto",
      };
      for (const [k, v] of Object.entries(target)) {
        if (toolsByFullName[k]) next[k] = v;
      }
    } else if (preset === "implementer") {
      const target: Record<string, ActivePolicy> = {
        "sandbox.read_file": "allow_auto",
        "sandbox.list_files": "allow_auto",
        "sandbox.search_text": "allow_auto",
        "sandbox.write_file": "require_approval",
        "sandbox.edit_file": "require_approval",
        "sandbox.write_draft_report": "require_approval",
        "board.list_notes": "allow_auto",
        "board.post_note": "allow_auto",
        "task.list": "allow_auto",
        "task.complete": "allow_auto",
      };
      for (const [k, v] of Object.entries(target)) {
        if (toolsByFullName[k]) next[k] = v;
      }
    } else if (preset === "coordinator") {
      const target: Record<string, ActivePolicy> = {
        "orchestrator.delegate_task": "allow_auto",
        "task.list": "allow_auto",
        "task.create": "allow_auto",
        "task.complete": "allow_auto",
        "task.request_human_input": "allow_auto",
        "board.list_notes": "allow_auto",
        "board.post_note": "allow_auto",
        "sandbox.write_report": "allow_auto",
        "conversation.search_messages": "allow_auto",
      };
      for (const [k, v] of Object.entries(target)) {
        if (toolsByFullName[k]) next[k] = v;
      }
    } else if (preset === "monitor") {
      const target: Record<string, ActivePolicy> = {
        "board.list_notes": "allow_auto",
        "board.post_note": "allow_auto",
        "memory.propose": "allow_auto",
        "memory.propose_fact": "allow_auto",
        "http.probe": "allow_auto",
        "sandbox.read_file": "allow_auto",
        "sandbox.list_files": "allow_auto",
        "sandbox.write_file": "allow_auto",
        "sandbox.edit_file": "allow_auto",
        "sandbox.write_report": "allow_auto",
        "orchestrator.delegate_task": "allow_auto",
        "mcp:playwright.browser_navigate": "allow_auto",
        "mcp:playwright.browser_snapshot": "allow_auto",
        "mcp:playwright.browser_evaluate": "allow_auto",
        "mcp:playwright.browser_click": "allow_auto",
        "mcp:playwright.browser_take_screenshot": "allow_auto",
        "mcp:playwright.browser_close": "allow_auto",
      };
      for (const [k, v] of Object.entries(target)) {
        if (toolsByFullName[k]) next[k] = v;
      }
    }
    setDraft(next);
  }

  async function handleApplyChanges() {
    if (diff.total === 0) return;
    onError(null);
    setStatusMsg(null);
    setSaving(true);
    try {
      const ops: Promise<unknown>[] = [];

      for (const item of diff.toUpsert) {
        const [toolName, ...rest] = item.fullName.split(".");
        const actionName = rest.join(".");
        const existing = permsByFullName[item.fullName];
        const constraints: Record<string, unknown> = existing?.constraints_json
          ? { ...existing.constraints_json }
          : {};
        const toolMeta = toolsByFullName[item.fullName];
        if (toolMeta?.risk_level === "mcp") {
          if (toolMeta.mcp_input_schema && !constraints.input_schema) {
            constraints.input_schema = toolMeta.mcp_input_schema;
          }
          if (toolMeta.description && !constraints.description) {
            constraints.description = toolMeta.description;
          }
        }
        ops.push(
          apiFetch(`/api/v1/projects/${projectId}/agents/${agentId}/permissions`, {
            method: "PUT",
            body: JSON.stringify({
              tool_name: toolName,
              action_name: actionName,
              policy: item.policy,
              constraints_json: constraints,
            }),
          })
        );
      }

      for (const perm of diff.toDelete) {
        ops.push(
          apiFetch(
            `/api/v1/projects/${projectId}/agents/${agentId}/permissions/${perm.id}`,
            { method: "DELETE" }
          )
        );
      }

      await Promise.all(ops);
      await onSaved();
      setStatusMsg(
        `Herramientas actualizadas para @${agentSlug} (${diff.toUpsert.length} activadas/actualizadas, ${diff.toDelete.length} revocadas).`
      );
    } catch (err) {
      onError(
        err instanceof Error ? err.message : "No se pudieron actualizar las herramientas"
      );
    } finally {
      setSaving(false);
    }
  }

  const selectedCount = Object.keys(draft).length;

  return (
    <div className="pt-4 border-t border-border-subtle space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-xs font-semibold text-foreground">
          <Wrench className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>
            Asignación Rápida de Herramientas ({selectedCount}/{allTools.length} habilitadas)
          </span>
        </h3>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-[11px] text-muted">
            <Sparkles className="h-3 w-3" aria-hidden="true" />
            <span>Presets:</span>
          </span>
          {(
            [
              { id: "readonly", label: "Solo lectura" },
              { id: "researcher", label: "Investigador" },
              { id: "implementer", label: "Implementador" },
              { id: "coordinator", label: "Coordinador" },
              { id: "monitor", label: "Monitor" },
              { id: "clear", label: "Ninguna" },
            ] as const
          ).map((preset) => (
            <button
              key={preset.id}
              type="button"
              onClick={() => applyPreset(preset.id)}
              className="rounded-lg border border-border-subtle bg-elevated px-2 py-1 text-[11px] font-medium text-secondary hover:text-accent hover:border-accent/50 transition-colors cursor-pointer"
            >
              {preset.label}
            </button>
          ))}
        </div>
      </div>

      <div className="relative">
        <Search
          className="h-3.5 w-3.5 text-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
          aria-hidden="true"
        />
        <input
          aria-label="Filtrar herramientas del checklist"
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
          placeholder="Filtrar herramientas por nombre, descripción o riesgo..."
          className="w-full rounded-xl border border-border-strong bg-input pl-8 pr-3 py-1.5 text-xs text-foreground placeholder:text-muted focus:border-accent"
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 max-h-80 overflow-y-auto pr-1">
        {groupedTools.map(([groupName, tools]) => {
          const checkedInGroup = tools.filter((t) => Boolean(draft[t.full_name])).length;
          const allChecked = checkedInGroup === tools.length;
          return (
            <div
              key={groupName}
              className="rounded-xl border border-border-subtle bg-elevated/60 p-3 space-y-2"
            >
              <div className="flex items-center justify-between gap-2 pb-1 border-b border-border-subtle">
                <span className="font-mono text-xs font-semibold text-foreground">
                  {groupName}{" "}
                  <span className="font-normal text-muted">
                    ({checkedInGroup}/{tools.length})
                  </span>
                </span>
                <button
                  type="button"
                  onClick={() => toggleGroup(tools)}
                  className="text-[11px] font-medium text-accent hover:underline cursor-pointer"
                >
                  {allChecked ? "Quitar todas" : "Marcar todas"}
                </button>
              </div>
              <ul className="space-y-1.5">
                {tools.map((tool) => {
                  const policy = draft[tool.full_name];
                  const checked = Boolean(policy);
                  return (
                    <li
                      key={tool.full_name}
                      className={`rounded-lg border px-2.5 py-1.5 transition-colors ${
                        checked
                          ? "border-accent/40 bg-surface"
                          : "border-transparent bg-surface/50"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <label className="flex items-start gap-2 min-w-0 flex-1 cursor-pointer">
                          <input
                            type="checkbox"
                            aria-label={`Habilitar herramienta ${tool.full_name}`}
                            checked={checked}
                            onChange={() => toggleTool(tool)}
                            className="mt-0.5 shrink-0"
                          />
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-mono text-xs font-medium text-foreground truncate">
                                {tool.action_name}
                              </span>
                              <span
                                className={`rounded-full border px-1.5 py-0.25 font-mono text-[10px] uppercase ${
                                  RISK_BADGE[tool.risk_level] || RISK_BADGE.medium
                                }`}
                              >
                                {tool.risk_level}
                              </span>
                            </div>
                            <p className="text-[11px] text-muted leading-snug line-clamp-2">
                              {tool.description}
                            </p>
                          </div>
                        </label>
                        {checked && (
                          <select
                            aria-label={`Política para ${tool.full_name}`}
                            value={policy}
                            onChange={(e) =>
                              changePolicy(tool.full_name, e.target.value as ActivePolicy)
                            }
                            className="rounded-lg border border-border-strong bg-input px-1.5 py-1 font-mono text-[11px] text-foreground focus:border-accent shrink-0"
                          >
                            <option value="allow_auto">auto</option>
                            <option value="require_approval">aprobar</option>
                          </select>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
        {groupedTools.length === 0 && (
          <p className="text-xs text-muted col-span-full">
            No se encontraron herramientas que coincidan con el filtro.
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button
          type="button"
          disabled={saving || diff.total === 0}
          onClick={() => void handleApplyChanges()}
          className="inline-flex items-center gap-1.5 rounded-xl bg-success px-3.5 py-2 text-xs font-semibold text-white hover:opacity-90 disabled:opacity-40 transition-opacity cursor-pointer"
        >
          <CheckSquare className="h-3.5 w-3.5" aria-hidden="true" />
          <span>
            {saving
              ? "Guardando herramientas..."
              : diff.total > 0
              ? `Guardar herramientas (${diff.total} cambio${diff.total === 1 ? "" : "s"})`
              : "Herramientas al día"}
          </span>
        </button>
        {diff.total > 0 && !saving && (
          <button
            type="button"
            onClick={() => {
              setDraft(buildInitialDraft(currentPermissions));
              setStatusMsg(null);
            }}
            className="inline-flex items-center gap-1 rounded-xl border border-border-strong bg-elevated px-3 py-2 text-xs font-medium text-secondary hover:text-foreground transition-colors cursor-pointer"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Descartar</span>
          </button>
        )}
        {statusMsg && (
          <p role="status" className="text-xs font-medium text-emerald-700 dark:text-emerald-300">
            {statusMsg}
          </p>
        )}
      </div>
    </div>
  );
}
