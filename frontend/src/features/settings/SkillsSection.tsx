"use client";

import { BookOpen, Link2, Plus, Trash2 } from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  AgentProfile,
  AgentSkillLinkItem,
  apiFetch,
  SkillPackItem,
} from "@/lib/api";

interface SkillsSectionProps {
  projectId: string;
  agents: AgentProfile[];
  onError: (msg: string | null) => void;
}

const inputClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";

export function SkillsSection({ projectId, agents, onError }: SkillsSectionProps) {
  const [skills, setSkills] = useState<SkillPackItem[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState("");
  const [agentSkills, setAgentSkills] = useState<AgentSkillLinkItem[]>([]);

  const [mode, setMode] = useState<"import" | "create">("import");
  const [importUrl, setImportUrl] = useState("");
  const [importSlug, setImportSlug] = useState("");
  const [isGlobal, setIsGlobal] = useState(false);

  const [newSlug, setNewSlug] = useState("");
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newContent, setNewContent] = useState("");
  const [busy, setBusy] = useState(false);

  const loadSkills = useCallback(async () => {
    try {
      const list = await apiFetch<SkillPackItem[]>(`/api/v1/projects/${projectId}/skills`);
      setSkills(list);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudieron cargar las skills");
    }
  }, [projectId, onError]);

  const loadAgentSkills = useCallback(
    async (agentId: string) => {
      if (!agentId) {
        setAgentSkills([]);
        return;
      }
      try {
        const list = await apiFetch<AgentSkillLinkItem[]>(
          `/api/v1/projects/${projectId}/agents/${agentId}/skills`
        );
        setAgentSkills(list);
      } catch (err) {
        onError(err instanceof Error ? err.message : "No se pudieron cargar skills del agente");
      }
    },
    [projectId, onError]
  );

  useEffect(() => {
    void loadSkills();
  }, [loadSkills]);

  useEffect(() => {
    if (!selectedAgentId && agents.length > 0) {
      setSelectedAgentId(agents[0].id);
    }
  }, [agents, selectedAgentId]);

  useEffect(() => {
    if (selectedAgentId) {
      void loadAgentSkills(selectedAgentId);
    }
  }, [selectedAgentId, loadAgentSkills]);

  async function handleImportSkill(e: FormEvent) {
    e.preventDefault();
    if (!importUrl.trim()) return;
    setBusy(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/skills/import`, {
        method: "POST",
        body: JSON.stringify({
          url: importUrl.trim(),
          slug: importSlug.trim() || null,
          is_global: isGlobal,
        }),
      });
      setImportUrl("");
      setImportSlug("");
      await loadSkills();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo importar la skill");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateSkill(e: FormEvent) {
    e.preventDefault();
    if (!newSlug.trim() || !newName.trim() || !newContent.trim()) return;
    setBusy(true);
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/skills`, {
        method: "POST",
        body: JSON.stringify({
          slug: newSlug.trim(),
          name: newName.trim(),
          description: newDesc.trim(),
          content_md: newContent.trim(),
          is_global: isGlobal,
        }),
      });
      setNewSlug("");
      setNewName("");
      setNewDesc("");
      setNewContent("");
      await loadSkills();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo crear la skill");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteSkill(skillId: string) {
    onError(null);
    try {
      await apiFetch(`/api/v1/projects/${projectId}/skills/${skillId}`, {
        method: "DELETE",
      });
      await loadSkills();
      if (selectedAgentId) await loadAgentSkills(selectedAgentId);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la skill");
    }
  }

  async function handleSetAgentSkillMode(
    skillId: string,
    loadMode: "always" | "on_demand" | "none"
  ) {
    if (!selectedAgentId) return;
    onError(null);
    try {
      if (loadMode === "none") {
        await apiFetch(
          `/api/v1/projects/${projectId}/agents/${selectedAgentId}/skills/${skillId}`,
          { method: "DELETE" }
        );
      } else {
        await apiFetch(
          `/api/v1/projects/${projectId}/agents/${selectedAgentId}/skills/${skillId}`,
          {
            method: "PUT",
            body: JSON.stringify({ load_mode: loadMode }),
          }
        );
      }
      await loadAgentSkills(selectedAgentId);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo actualizar la skill del agente");
    }
  }

  return (
    <section className="md:col-span-2 rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <BookOpen className="h-4 w-4 text-accent" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-foreground">
            Skills Dinámicas e Importables ({skills.length})
          </h2>
        </div>
        <div className="flex items-center gap-1.5 text-[11px]">
          <button
            type="button"
            onClick={() => setMode("import")}
            className={`rounded-lg px-2.5 py-1 font-medium cursor-pointer ${
              mode === "import"
                ? "bg-accent text-accent-foreground"
                : "border border-border-strong bg-elevated text-secondary"
            }`}
          >
            Importar GitHub / URL
          </button>
          <button
            type="button"
            onClick={() => setMode("create")}
            className={`rounded-lg px-2.5 py-1 font-medium cursor-pointer ${
              mode === "create"
                ? "bg-accent text-accent-foreground"
                : "border border-border-strong bg-elevated text-secondary"
            }`}
          >
            Crear Markdown
          </button>
        </div>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-3">
          {mode === "import" ? (
            <form onSubmit={handleImportSkill} className="space-y-2">
              <input
                aria-label="URL de SKILL.md en GitHub o raw"
                value={importUrl}
                onChange={(e) => setImportUrl(e.target.value)}
                placeholder="https://github.com/owner/repo/blob/main/SKILL.md"
                className={inputClass}
              />
              <div className="flex items-center gap-2">
                <input
                  aria-label="Slug opcional de la skill"
                  value={importSlug}
                  onChange={(e) => setImportSlug(e.target.value)}
                  placeholder="Slug opcional (ej: code-review)"
                  className={inputClass}
                />
                <label className="flex items-center gap-1.5 text-[11px] text-secondary shrink-0">
                  <input
                    type="checkbox"
                    checked={isGlobal}
                    onChange={(e) => setIsGlobal(e.target.checked)}
                  />
                  <span>Global</span>
                </label>
              </div>
              <button
                type="submit"
                disabled={busy || !importUrl.trim()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 cursor-pointer"
              >
                <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{busy ? "Importando..." : "Importar Skill"}</span>
              </button>
            </form>
          ) : (
            <form onSubmit={handleCreateSkill} className="space-y-2">
              <div className="grid grid-cols-2 gap-2">
                <input
                  aria-label="Slug de la skill"
                  value={newSlug}
                  onChange={(e) => setNewSlug(e.target.value)}
                  placeholder="slug (ej: sql-tuning)"
                  className={inputClass}
                />
                <input
                  aria-label="Nombre de la skill"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="Nombre visible"
                  className={inputClass}
                />
              </div>
              <input
                aria-label="Descripción breve de la skill"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
                placeholder="Cuándo debe cargarla el agente (para índice on-demand)"
                className={inputClass}
              />
              <textarea
                aria-label="Instrucciones Markdown de la skill"
                rows={4}
                value={newContent}
                onChange={(e) => setNewContent(e.target.value)}
                placeholder="# Instrucciones..."
                className={inputClass}
              />
              <div className="flex items-center justify-between gap-2">
                <label className="flex items-center gap-1.5 text-[11px] text-secondary">
                  <input
                    type="checkbox"
                    checked={isGlobal}
                    onChange={(e) => setIsGlobal(e.target.checked)}
                  />
                  <span>Compartir globalmente</span>
                </label>
                <button
                  type="submit"
                  disabled={busy || !newSlug.trim() || !newName.trim() || !newContent.trim()}
                  className="inline-flex items-center gap-1 rounded-xl bg-accent px-3.5 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Guardar Skill</span>
                </button>
              </div>
            </form>
          )}

          <ul className="space-y-1.5 max-h-56 overflow-y-auto scrollbar-thin">
            {skills.map((sk) => (
              <li
                key={sk.id}
                className="flex items-start justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono font-semibold text-foreground">{sk.slug}</span>
                    <span className="text-secondary">{sk.name}</span>
                    <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-muted border border-border-subtle">
                      {sk.project_id === null ? "global" : "proyecto"} · {sk.source_type}
                    </span>
                  </div>
                  {sk.description && (
                    <p className="mt-0.5 text-[11px] text-muted line-clamp-2">{sk.description}</p>
                  )}
                </div>
                <button
                  type="button"
                  aria-label={`Eliminar skill ${sk.slug}`}
                  onClick={() => void handleDeleteSkill(sk.id)}
                  className="rounded-lg p-1 text-muted hover:text-red-500 cursor-pointer shrink-0"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        </div>

        <div className="space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor="skills-agent-select"
              className="text-xs font-medium text-foreground"
            >
              Asignar a agente:
            </label>
            <select
              id="skills-agent-select"
              aria-label="Agente para asignar skills"
              value={selectedAgentId}
              onChange={(e) => setSelectedAgentId(e.target.value)}
              className="rounded-xl border border-border-strong bg-input px-2.5 py-1.5 text-xs text-foreground focus:border-accent"
            >
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  @{a.slug} ({a.name})
                </option>
              ))}
            </select>
          </div>
          <p className="text-[11px] text-muted">
            <strong>Siempre:</strong> se inyecta en cada turno.{" "}
            <strong>Bajo demanda:</strong> aparece en el índice y el agente la carga con{" "}
            <code className="font-mono">skills.load</code> solo cuando la necesita.
          </p>
          {skills.length === 0 ? (
            <p className="text-xs text-muted">Importá o creá una skill para asignarla.</p>
          ) : (
            <ul className="space-y-1.5 max-h-56 overflow-y-auto scrollbar-thin">
              {skills.map((sk) => {
                const link = agentSkills.find((l) => l.skill_id === sk.id);
                const currentMode = link ? link.load_mode : "none";
                return (
                  <li
                    key={sk.id}
                    className="flex items-center justify-between gap-2 rounded-xl border border-border-subtle bg-elevated px-3 py-1.5 text-xs"
                  >
                    <span className="font-mono truncate text-foreground">{sk.slug}</span>
                    <select
                      aria-label={`Modo de carga de ${sk.slug}`}
                      value={currentMode}
                      onChange={(e) =>
                        void handleSetAgentSkillMode(
                          sk.id,
                          e.target.value as "always" | "on_demand" | "none"
                        )
                      }
                      className="rounded-lg border border-border-strong bg-surface px-2 py-1 text-[11px] text-foreground focus:border-accent"
                    >
                      <option value="none">Sin asignar</option>
                      <option value="on_demand">Bajo demanda</option>
                      <option value="always">Siempre</option>
                    </select>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
