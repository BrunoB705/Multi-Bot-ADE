"use client";

import { Bot, Check, Cpu, FolderGit2, KeyRound, Sparkles, Terminal, Users, X } from "lucide-react";
import { useEffect, useState } from "react";
import {
  apiFetch,
  DetectedCliItem,
  OnboardingBootstrapResult,
  OnboardingStatus,
} from "@/lib/api";

interface OnboardingWizardModalProps {
  open: boolean;
  status: OnboardingStatus | null;
  onClose: () => void;
  onDismissForNow: () => void;
  onCompleted: (result: OnboardingBootstrapResult) => Promise<void>;
}

const HTTP_PRESET_OPTIONS = [
  {
    id: "opencode_zen",
    label: "OpenCode Zen / Go",
    provider_type: "opencode",
    base_url: "https://opencode.ai/zen/go/v1",
    default_model: "anthropic/claude-sonnet-4",
    needsKey: true,
  },
  {
    id: "openai",
    label: "OpenAI API",
    provider_type: "openai_compatible",
    base_url: "https://api.openai.com/v1",
    default_model: "gpt-4.1-mini",
    needsKey: true,
  },
  {
    id: "ollama",
    label: "Ollama Local",
    provider_type: "openai_compatible",
    base_url: "http://127.0.0.1:11434/v1",
    default_model: "qwen2.5-coder:7b",
    needsKey: false,
  },
  {
    id: "lmstudio",
    label: "LM Studio Local",
    provider_type: "openai_compatible",
    base_url: "http://127.0.0.1:1234/v1",
    default_model: "local-model",
    needsKey: false,
  },
];

export function OnboardingWizardModal({
  open,
  status,
  onClose,
  onDismissForNow,
  onCompleted,
}: OnboardingWizardModalProps) {
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [engineTab, setEngineTab] = useState<"cli" | "http" | "demo">("cli");
  const [selectedCliType, setSelectedCliType] = useState<string>("claude_code_cli");
  const [providerName, setProviderName] = useState<string>("Claude Code CLI");
  const [providerType, setProviderType] = useState<string>("claude_code_cli");
  const [providerUrl, setProviderUrl] = useState<string>("cli://claude-code");
  const [apiKey, setApiKey] = useState<string>("");
  const [modelId, setModelId] = useState<string>("sonnet");

  const [projectName, setProjectName] = useState<string>("Mi Primer Proyecto");
  const [gitLocalPath, setGitLocalPath] = useState<string>("");
  const [teamPreset, setTeamPreset] = useState<
    "dev_team" | "fullstack_team" | "research_team" | "solo_coder"
  >("dev_team");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !status) return;
    const firstDetected = status.detected_clis.find((c) => c.detected);
    if (firstDetected) {
      setEngineTab("cli");
      setSelectedCliType(firstDetected.provider_type);
      setProviderName(firstDetected.label);
      setProviderType(firstDetected.provider_type);
      setProviderUrl(firstDetected.default_base_url);
      setModelId(firstDetected.default_model);
    } else {
      setEngineTab("http");
      setProviderName("OpenCode Zen / Go");
      setProviderType("opencode");
      setProviderUrl("https://opencode.ai/zen/go/v1");
      setModelId("anthropic/claude-sonnet-4");
    }
    setStep(1);
    setError(null);
  }, [open, status]);

  if (!open) return null;

  const detectedClis: DetectedCliItem[] = status?.detected_clis ?? [];
  const teamPresets = status?.team_presets ?? [
    {
      id: "dev_team",
      name: "Equipo de Desarrollo",
      description: "Coordinator, Coder, Reviewer y QA listos para programar.",
      slugs: ["coordinator", "coder", "reviewer", "qa"],
    },
    {
      id: "fullstack_team",
      name: "Equipo Full-Stack",
      description: "Coordinator, Backend, Frontend y QA.",
      slugs: ["coordinator", "backend", "frontend", "qa"],
    },
    {
      id: "research_team",
      name: "Investigación y Análisis",
      description: "Coordinator, Researcher y Reviewer.",
      slugs: ["coordinator", "researcher", "reviewer"],
    },
    {
      id: "solo_coder",
      name: "Coder Individual",
      description: "Un agente programador directo.",
      slugs: ["coder"],
    },
  ];

  function selectCliOption(cli: DetectedCliItem) {
    setEngineTab("cli");
    setSelectedCliType(cli.provider_type);
    setProviderName(cli.label);
    setProviderType(cli.provider_type);
    setProviderUrl(cli.default_base_url);
    setModelId(cli.default_model);
  }

  function selectHttpPreset(presetId: string) {
    const found = HTTP_PRESET_OPTIONS.find((p) => p.id === presetId);
    if (!found) return;
    setEngineTab("http");
    setProviderName(found.label);
    setProviderType(found.provider_type);
    setProviderUrl(found.base_url);
    setModelId(found.default_model);
  }

  async function handleFinish() {
    if (!projectName.trim()) {
      setError("El nombre del proyecto es obligatorio.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await apiFetch<OnboardingBootstrapResult>(
        "/api/v1/workspace/onboarding/bootstrap",
        {
          method: "POST",
          body: JSON.stringify({
            project_name: projectName.trim(),
            git_local_path: gitLocalPath.trim() || null,
            team_preset: teamPreset,
            provider_mode: engineTab === "demo" ? "demo" : "create",
            provider_name: providerName.trim() || "Proveedor Principal",
            provider_type: engineTab === "demo" ? "openai_compatible" : providerType,
            provider_base_url: engineTab === "demo" ? "" : providerUrl.trim(),
            api_key: engineTab === "demo" ? null : apiKey.trim() || null,
            model_id: engineTab === "demo" ? "mock-default" : modelId.trim() || "mock-default",
          }),
        }
      );
      await onCompleted(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo completar el asistente inicial.");
    } finally {
      setSubmitting(false);
    }
  }

  const chosenPreset = teamPresets.find((t) => t.id === teamPreset) ?? teamPresets[0];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-xs p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="onboarding-wizard-title"
    >
      <div className="w-full max-w-2xl rounded-2xl border border-border-subtle bg-surface shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="flex items-center justify-between gap-3 border-b border-border-subtle px-5 py-4 bg-elevated/60">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-accent/15 text-accent">
              <Sparkles className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h2 id="onboarding-wizard-title" className="text-sm font-semibold text-foreground">
                Bienvenido a Multi-Bot ADE
              </h2>
              <p className="text-[11px] text-secondary">
                Configurá tu motor de IA, proyecto y equipo de agentes en 3 pasos.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Cerrar asistente"
            className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-surface-hover cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Stepper */}
        <div className="flex items-center gap-2 border-b border-border-subtle px-5 py-2.5 text-[11px] bg-canvas/30">
          {[
            { num: 1, label: "1. Motor de IA" },
            { num: 2, label: "2. Proyecto y Equipo" },
            { num: 3, label: "3. Crear y Chatear" },
          ].map((item) => (
            <button
              key={item.num}
              type="button"
              onClick={() => setStep(item.num as 1 | 2 | 3)}
              className={`rounded-lg px-2.5 py-1 font-medium transition-colors cursor-pointer ${
                step === item.num
                  ? "bg-accent text-accent-foreground"
                  : step > item.num
                    ? "bg-accent/15 text-accent"
                    : "text-muted hover:text-foreground"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
          {error && (
            <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-400">
              {error}
            </div>
          )}

          {step === 1 && (
            <div className="space-y-4">
              <div className="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  onClick={() => setEngineTab("cli")}
                  className={`rounded-xl border p-2.5 text-left transition-colors cursor-pointer ${
                    engineTab === "cli"
                      ? "border-accent bg-accent/10 text-foreground"
                      : "border-border-subtle bg-elevated text-secondary hover:text-foreground"
                  }`}
                >
                  <Terminal className="h-4 w-4 mb-1 text-accent" />
                  <p className="font-semibold">CLIs Locales</p>
                  <p className="text-[11px] text-muted">Claude, Codex, Gemini, OpenCode</p>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setEngineTab("http");
                    if (providerType === "claude_code_cli" || providerType === "codex_cli") {
                      selectHttpPreset("opencode_zen");
                    }
                  }}
                  className={`rounded-xl border p-2.5 text-left transition-colors cursor-pointer ${
                    engineTab === "http"
                      ? "border-accent bg-accent/10 text-foreground"
                      : "border-border-subtle bg-elevated text-secondary hover:text-foreground"
                  }`}
                >
                  <KeyRound className="h-4 w-4 mb-1 text-accent" />
                  <p className="font-semibold">API / Ollama</p>
                  <p className="text-[11px] text-muted">OpenAI-compatible u Ollama local</p>
                </button>
                <button
                  type="button"
                  onClick={() => setEngineTab("demo")}
                  className={`rounded-xl border p-2.5 text-left transition-colors cursor-pointer ${
                    engineTab === "demo"
                      ? "border-accent bg-accent/10 text-foreground"
                      : "border-border-subtle bg-elevated text-secondary hover:text-foreground"
                  }`}
                >
                  <Bot className="h-4 w-4 mb-1 text-accent" />
                  <p className="font-semibold">Modo Demo</p>
                  <p className="text-[11px] text-muted">Explorar sin API key ni CLI</p>
                </button>
              </div>

              {engineTab === "cli" && (
                <div className="space-y-3">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {detectedClis.map((cli) => {
                      const active = selectedCliType === cli.provider_type;
                      return (
                        <button
                          key={cli.provider_type}
                          type="button"
                          onClick={() => selectCliOption(cli)}
                          className={`rounded-xl border p-2.5 text-left transition-colors cursor-pointer ${
                            active
                              ? "border-accent bg-accent/10"
                              : "border-border-subtle bg-elevated hover:border-border-strong"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-foreground">{cli.label}</span>
                            <span
                              className={`rounded-md px-1.5 py-0.5 font-mono text-[10px] ${
                                cli.detected
                                  ? "bg-emerald-500/15 text-emerald-400"
                                  : "bg-surface text-muted"
                              }`}
                            >
                              {cli.detected ? "Detectado" : "No en PATH"}
                            </span>
                          </div>
                          <p className="mt-1 text-[11px] font-mono text-muted truncate">
                            {cli.default_base_url} · modelo: {cli.default_model}
                          </p>
                        </button>
                      );
                    })}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <div>
                      <label className="block text-[11px] text-secondary mb-1">
                        Modelo por defecto
                      </label>
                      <input
                        value={modelId}
                        onChange={(e) => setModelId(e.target.value)}
                        className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] text-secondary mb-1">
                        API Key (opcional si ya iniciaste sesión CLI)
                      </label>
                      <input
                        type="password"
                        value={apiKey}
                        onChange={(e) => setApiKey(e.target.value)}
                        placeholder="Opcional"
                        className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                      />
                    </div>
                  </div>
                </div>
              )}

              {engineTab === "http" && (
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-1.5">
                    {HTTP_PRESET_OPTIONS.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => selectHttpPreset(opt.id)}
                        className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium cursor-pointer ${
                          providerUrl === opt.base_url
                            ? "border-accent bg-accent/15 text-accent"
                            : "border-border-subtle bg-elevated text-secondary hover:text-foreground"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <div>
                      <label className="block text-[11px] text-secondary mb-1">
                        Nombre del proveedor
                      </label>
                      <input
                        value={providerName}
                        onChange={(e) => setProviderName(e.target.value)}
                        className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] text-secondary mb-1">
                        Base URL
                      </label>
                      <input
                        value={providerUrl}
                        onChange={(e) => setProviderUrl(e.target.value)}
                        placeholder="https://api.openai.com/v1"
                        className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] text-secondary mb-1">Modelo</label>
                      <input
                        value={modelId}
                        onChange={(e) => setModelId(e.target.value)}
                        className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] text-secondary mb-1">
                        API Key (opcional para Ollama/LM Studio)
                      </label>
                      <input
                        type="password"
                        value={apiKey}
                        onChange={(e) => setApiKey(e.target.value)}
                        placeholder="sk-..."
                        className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                      />
                    </div>
                  </div>
                </div>
              )}

              {engineTab === "demo" && (
                <div className="rounded-xl border border-border-subtle bg-elevated p-3.5 text-secondary">
                  <p className="font-medium text-foreground">Modo Demo Local</p>
                  <p className="mt-1 text-[11px]">
                    Crea tu proyecto, equipo de agentes y sala inicial sin configurar API keys.
                    Podrás conectar un proveedor real más tarde desde Ajustes.
                  </p>
                </div>
              )}
            </div>
          )}

          {step === 2 && (
            <div className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] text-secondary mb-1">
                    Nombre del proyecto
                  </label>
                  <input
                    value={projectName}
                    onChange={(e) => setProjectName(e.target.value)}
                    placeholder="Ej: Mi App SaaS"
                    className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground"
                  />
                </div>
                <div>
                  <label className="flex items-center gap-1 text-[11px] text-secondary mb-1">
                    <FolderGit2 className="h-3.5 w-3.5 text-muted" />
                    <span>Ruta local del repo Git (opcional)</span>
                  </label>
                  <input
                    value={gitLocalPath}
                    onChange={(e) => setGitLocalPath(e.target.value)}
                    placeholder="Ej: C:\repos\mi-proyecto"
                    className="w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground font-mono"
                  />
                </div>
              </div>

              <div>
                <div className="flex items-center gap-1.5 text-[11px] text-secondary mb-2">
                  <Users className="h-3.5 w-3.5 text-accent" />
                  <span>Elegí el equipo inicial de agentes</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  {teamPresets.map((preset) => {
                    const selected = teamPreset === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() =>
                          setTeamPreset(
                            preset.id as
                              | "dev_team"
                              | "fullstack_team"
                              | "research_team"
                              | "solo_coder"
                          )
                        }
                        className={`rounded-xl border p-3 text-left transition-colors cursor-pointer ${
                          selected
                            ? "border-accent bg-accent/10"
                            : "border-border-subtle bg-elevated hover:border-border-strong"
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-foreground">{preset.name}</span>
                          {selected && <Check className="h-4 w-4 text-accent" />}
                        </div>
                        <p className="mt-1 text-[11px] text-secondary">{preset.description}</p>
                        <div className="mt-2 flex flex-wrap gap-1">
                          {preset.slugs.map((slug) => (
                            <span
                              key={slug}
                              className="rounded-md bg-surface px-1.5 py-0.5 font-mono text-[10px] text-muted border border-border-subtle"
                            >
                              @{slug}
                            </span>
                          ))}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="rounded-xl border border-border-subtle bg-elevated p-4 space-y-2.5">
              <div className="flex items-center gap-2 font-semibold text-foreground">
                <Cpu className="h-4 w-4 text-accent" />
                <span>Resumen de configuración</span>
              </div>
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <span className="text-muted">Proyecto:</span>
                <span className="font-medium text-foreground">{projectName || "—"}</span>
                <span className="text-muted">Repo Git local:</span>
                <span className="font-mono text-foreground">{gitLocalPath.trim() || "Sandbox"}</span>
                <span className="text-muted">Motor de IA:</span>
                <span className="font-medium text-foreground">
                  {engineTab === "demo"
                    ? "Modo Demo (mock-default)"
                    : `${providerName} (${providerType} · ${modelId})`}
                </span>
                <span className="text-muted">Equipo:</span>
                <span className="font-medium text-foreground">
                  {chosenPreset?.name} ({chosenPreset?.slugs.map((s) => `@${s}`).join(", ")})
                </span>
              </div>
              <p className="text-[11px] text-secondary pt-1">
                Al confirmar se crearán el proyecto, el equipo con sus herramientas seguras y una
                sala lista para empezar a conversar.
              </p>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle px-5 py-3.5 bg-elevated/40">
          <button
            type="button"
            onClick={onDismissForNow}
            className="text-xs text-muted hover:text-foreground cursor-pointer"
          >
            Omitir por ahora
          </button>
          <div className="flex items-center gap-2">
            {step > 1 && (
              <button
                type="button"
                onClick={() => setStep((s) => (s === 3 ? 2 : 1))}
                className="rounded-xl border border-border-strong bg-elevated px-3.5 py-2 text-xs font-medium text-foreground hover:bg-surface-hover cursor-pointer"
              >
                Anterior
              </button>
            )}
            {step < 3 ? (
              <button
                type="button"
                onClick={() => setStep((s) => (s === 1 ? 2 : 3))}
                className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover cursor-pointer"
              >
                Siguiente
              </button>
            ) : (
              <button
                type="button"
                disabled={submitting}
                onClick={handleFinish}
                className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 cursor-pointer"
              >
                {submitting ? "Creando workspace..." : "Crear proyecto y empezar"}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
