"use client";

import { CheckCircle2, Info, Link2, MessageCircle, RefreshCw, Trash2, X } from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  ChannelBindingItem,
  ChannelBridgeItem,
  Conversation,
  SecretItem,
} from "@/lib/api";

interface ChannelsBridgeSectionProps {
  projectId: string;
  secrets: SecretItem[];
  onError: (msg: string | null) => void;
}

const inputClass =
  "w-full rounded-xl border border-border-strong bg-input px-3 py-2 text-xs text-foreground placeholder:text-muted focus:border-accent";
const selectClass =
  "w-full rounded-xl border border-border-strong bg-input px-2.5 py-2 text-xs text-foreground focus:border-accent";

interface PlatformDraft {
  is_enabled: boolean;
  bot_token_credential_id: string;
  allowed_users_text: string;
  default_conversation_id: string;
  notify_approvals: boolean;
}

const EMPTY_DRAFT: PlatformDraft = {
  is_enabled: false,
  bot_token_credential_id: "",
  allowed_users_text: "",
  default_conversation_id: "",
  notify_approvals: true,
};

export function ChannelsBridgeSection({
  projectId,
  secrets,
  onError,
}: ChannelsBridgeSectionProps) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [bindings, setBindings] = useState<ChannelBindingItem[]>([]);
  const [drafts, setDrafts] = useState<Record<"telegram" | "discord", PlatformDraft>>({
    telegram: { ...EMPTY_DRAFT },
    discord: { ...EMPTY_DRAFT },
  });
  const [savingPlatform, setSavingPlatform] = useState<string | null>(null);
  const [testingPlatform, setTestingPlatform] = useState<string | null>(null);
  const [statusMsgByPlatform, setStatusMsgByPlatform] = useState<Record<string, string>>({});

  const [bindPlatform, setBindPlatform] = useState<"telegram" | "discord">("telegram");
  const [bindChatId, setBindChatId] = useState("");
  const [bindLabel, setBindLabel] = useState("");
  const [bindConvId, setBindConvId] = useState("");
  const [infoPlatform, setInfoPlatform] = useState<"telegram" | "discord" | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [bridgeList, bindingList, convList] = await Promise.all([
        apiFetch<ChannelBridgeItem[]>("/api/v1/channels/bridges").catch(() => []),
        apiFetch<ChannelBindingItem[]>("/api/v1/channels/bindings").catch(() => []),
        apiFetch<Conversation[]>(`/api/v1/projects/${projectId}/conversations`).catch(() => []),
      ]);
      setBindings(bindingList);
      setConversations(convList);
      setBindConvId((prev) => prev || convList[0]?.id || "");

      setDrafts((prev) => {
        const next = { ...prev };
        for (const b of bridgeList) {
          if (b.platform === "telegram" || b.platform === "discord") {
            next[b.platform] = {
              is_enabled: b.is_enabled,
              bot_token_credential_id: b.bot_token_credential_id || "",
              allowed_users_text: (b.allowed_external_user_ids_json || []).join(", "),
              default_conversation_id: b.default_conversation_id || "",
              notify_approvals: b.notify_approvals,
            };
          }
        }
        return next;
      });
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudieron cargar los canales externos");
    }
  }, [projectId, onError]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  async function handleSavePlatform(platform: "telegram" | "discord") {
    const d = drafts[platform];
    setSavingPlatform(platform);
    onError(null);
    const allowedIds = d.allowed_users_text
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await apiFetch<ChannelBridgeItem>(`/api/v1/channels/bridges/${platform}`, {
        method: "PUT",
        body: JSON.stringify({
          is_enabled: d.is_enabled,
          bot_token_credential_id: d.bot_token_credential_id || null,
          allowed_external_user_ids_json: allowedIds,
          default_project_id: projectId,
          default_conversation_id: d.default_conversation_id || null,
          notify_approvals: d.notify_approvals,
        }),
      });
      setStatusMsgByPlatform((prev) => ({
        ...prev,
        [platform]: "Configuración guardada (requiere ADE_ENABLE_CHANNEL_BRIDGES=true en el worker).",
      }));
      await loadData();
    } catch (err) {
      onError(err instanceof Error ? err.message : `No se pudo guardar ${platform}`);
    } finally {
      setSavingPlatform(null);
    }
  }

  async function handleTestPlatform(platform: "telegram" | "discord") {
    const d = drafts[platform];
    setTestingPlatform(platform);
    onError(null);
    try {
      const res = await apiFetch<{ ok: boolean; username?: string; id?: string }>(
        `/api/v1/channels/bridges/${platform}/test`,
        {
          method: "POST",
          body: JSON.stringify({
            bot_token_credential_id: d.bot_token_credential_id || null,
          }),
        }
      );
      setStatusMsgByPlatform((prev) => ({
        ...prev,
        [platform]: `Conectado como @${res.username || res.id || platform}`,
      }));
    } catch (err) {
      onError(err instanceof Error ? err.message : `Error probando conexión con ${platform}`);
    } finally {
      setTestingPlatform(null);
    }
  }

  async function handleCreateBinding(e: FormEvent) {
    e.preventDefault();
    if (!bindChatId.trim() || !bindConvId) return;
    onError(null);
    try {
      await apiFetch<ChannelBindingItem>("/api/v1/channels/bindings", {
        method: "POST",
        body: JSON.stringify({
          platform: bindPlatform,
          external_chat_id: bindChatId.trim(),
          external_label: bindLabel.trim(),
          project_id: projectId,
          conversation_id: bindConvId,
        }),
      });
      setBindChatId("");
      setBindLabel("");
      await loadData();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo vincular el canal externo");
    }
  }

  async function handleDeleteBinding(id: string) {
    onError(null);
    try {
      await apiFetch(`/api/v1/channels/bindings/${id}`, { method: "DELETE" });
      await loadData();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar la vinculación");
    }
  }

  return (
    <section className="md:col-span-2 rounded-2xl border border-border-subtle border-l-4 border-l-accent bg-surface p-4 shadow-xs space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <MessageCircle className="h-4 w-4 text-accent" aria-hidden="true" />
          <span>Canales Externos (Discord &amp; Telegram)</span>
        </h2>
        <span className="text-[11px] text-muted">
          Chateá con tus bots y aprobá acciones críticas desde el celular o Discord.
        </span>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {(["telegram", "discord"] as const).map((platform) => {
          const d = drafts[platform];
          const label = platform === "telegram" ? "Telegram Bot" : "Discord Bot";
          return (
            <div
              key={platform}
              className="rounded-xl border border-border-subtle bg-elevated/50 p-3.5 space-y-2.5 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <span className="font-semibold text-foreground">{label}</span>
                  <button
                    type="button"
                    onClick={() => setInfoPlatform(platform)}
                    aria-label={`Cómo vincular ${label}`}
                    title={`Cómo vincular ${label}`}
                    className="rounded-full p-0.5 text-muted hover:text-accent hover:bg-surface transition-colors cursor-pointer"
                  >
                    <Info className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
                <label className="inline-flex items-center gap-1.5 text-[11px] text-secondary cursor-pointer">
                  <input
                    type="checkbox"
                    checked={d.is_enabled}
                    onChange={(e) =>
                      setDrafts((prev) => ({
                        ...prev,
                        [platform]: { ...prev[platform], is_enabled: e.target.checked },
                      }))
                    }
                    className="rounded border-border-strong accent-accent"
                  />
                  <span>Habilitado</span>
                </label>
              </div>

              <select
                aria-label={`Secreto del token para ${label}`}
                value={d.bot_token_credential_id}
                onChange={(e) =>
                  setDrafts((prev) => ({
                    ...prev,
                    [platform]: {
                      ...prev[platform],
                      bot_token_credential_id: e.target.value,
                    },
                  }))
                }
                className={selectClass}
              >
                <option value="">Seleccionar secreto del Bot Token...</option>
                {secrets.map((s) => (
                  <option key={s.id} value={s.id}>
                    Secreto: {s.name}
                  </option>
                ))}
              </select>

              <input
                aria-label={`User IDs autorizados en ${label}`}
                value={d.allowed_users_text}
                onChange={(e) =>
                  setDrafts((prev) => ({
                    ...prev,
                    [platform]: { ...prev[platform], allowed_users_text: e.target.value },
                  }))
                }
                placeholder="User IDs autorizados (separados por coma, obligatorio)"
                className={`${inputClass} font-mono text-[11px]`}
              />

              <select
                aria-label={`Sala por defecto para ${label}`}
                value={d.default_conversation_id}
                onChange={(e) =>
                  setDrafts((prev) => ({
                    ...prev,
                    [platform]: {
                      ...prev[platform],
                      default_conversation_id: e.target.value,
                    },
                  }))
                }
                className={selectClass}
              >
                <option value="">Sala por defecto del proyecto...</option>
                {conversations.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
              </select>

              <label className="inline-flex items-center gap-1.5 text-[11px] text-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={d.notify_approvals}
                  onChange={(e) =>
                    setDrafts((prev) => ({
                      ...prev,
                      [platform]: { ...prev[platform], notify_approvals: e.target.checked },
                    }))
                  }
                  className="rounded border-border-strong accent-accent"
                />
                <span>Enviar botones de Aprobación Humana a este canal</span>
              </label>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  disabled={savingPlatform === platform}
                  onClick={() => void handleSavePlatform(platform)}
                  className="rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 cursor-pointer"
                >
                  {savingPlatform === platform ? "Guardando..." : "Guardar"}
                </button>
                <button
                  type="button"
                  disabled={testingPlatform === platform || !d.bot_token_credential_id}
                  onClick={() => void handleTestPlatform(platform)}
                  className="inline-flex items-center gap-1 rounded-xl border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-foreground hover:bg-canvas disabled:opacity-50 cursor-pointer"
                >
                  <RefreshCw
                    className={`h-3 w-3 ${testingPlatform === platform ? "animate-spin" : ""}`}
                    aria-hidden="true"
                  />
                  <span>Probar token</span>
                </button>
              </div>

              {statusMsgByPlatform[platform] && (
                <p className="flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-300">
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{statusMsgByPlatform[platform]}</span>
                </p>
              )}
            </div>
          );
        })}
      </div>

      {/* Vinculación de Chats/Canales externos ↔ Salas */}
      <div className="rounded-xl border border-border-subtle bg-elevated/40 p-3.5 space-y-2.5 text-xs">
        <div className="flex items-center gap-1.5 font-semibold text-foreground">
          <Link2 className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>Vincular Chat / Canal externo a una Sala</span>
        </div>
        <form onSubmit={(e) => void handleCreateBinding(e)} className="grid grid-cols-1 sm:grid-cols-4 gap-2">
          <select
            aria-label="Plataforma de vinculación"
            value={bindPlatform}
            onChange={(e) => setBindPlatform(e.target.value as "telegram" | "discord")}
            className={selectClass}
          >
            <option value="telegram">Telegram</option>
            <option value="discord">Discord</option>
          </select>
          <input
            aria-label="ID de chat o canal externo"
            value={bindChatId}
            onChange={(e) => setBindChatId(e.target.value)}
            placeholder="Chat/Channel ID (ej: -100123...)"
            className={`${inputClass} font-mono`}
          />
          <select
            aria-label="Sala destino"
            value={bindConvId}
            onChange={(e) => setBindConvId(e.target.value)}
            className={selectClass}
          >
            <option value="">Elegir sala...</option>
            {conversations.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
          <div className="flex items-center gap-1.5">
            <input
              aria-label="Etiqueta opcional del canal"
              value={bindLabel}
              onChange={(e) => setBindLabel(e.target.value)}
              placeholder="Etiqueta (ej: #dev)"
              className={inputClass}
            />
            <button
              type="submit"
              className="shrink-0 rounded-xl bg-foreground px-3 py-2 text-xs font-semibold text-canvas hover:opacity-90 cursor-pointer"
            >
              Vincular
            </button>
          </div>
        </form>

        {bindings.length > 0 && (
          <ul className="space-y-1">
            {bindings.map((b) => {
              const convName =
                conversations.find((c) => c.id === b.conversation_id)?.title || b.conversation_id;
              return (
                <li
                  key={b.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-border-subtle bg-surface px-2.5 py-1.5"
                >
                  <div className="min-w-0 truncate">
                    <span className="rounded border border-border-subtle bg-elevated px-1.5 py-0.25 font-mono text-[10px] uppercase mr-1.5">
                      {b.platform}
                    </span>
                    <span className="font-mono text-[11px] text-foreground">
                      {b.external_chat_id}
                    </span>
                    {b.external_label && (
                      <span className="text-muted ml-1">({b.external_label})</span>
                    )}
                    <span className="text-muted mx-1.5">→</span>
                    <span className="text-secondary font-medium">{convName}</span>
                  </div>
                  <button
                    type="button"
                    aria-label={`Eliminar vinculación ${b.external_chat_id}`}
                    onClick={() => void handleDeleteBinding(b.id)}
                    className="rounded p-1 text-muted hover:text-danger cursor-pointer"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {infoPlatform && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="channel-help-title"
          onClick={() => setInfoPlatform(null)}
        >
          <div
            className="w-full max-w-lg rounded-2xl border border-border-subtle bg-surface shadow-2xl overflow-hidden text-xs"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2 border-b border-border-subtle px-5 py-3.5 bg-elevated/60">
              <div className="flex items-center gap-2">
                <Info className="h-4 w-4 text-accent" aria-hidden="true" />
                <h3 id="channel-help-title" className="text-sm font-semibold text-foreground">
                  {infoPlatform === "discord"
                    ? "Cómo vincular Discord Bot"
                    : "Cómo vincular Telegram Bot"}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setInfoPlatform(null)}
                aria-label="Cerrar guía"
                className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface-hover cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="p-5 space-y-3 text-secondary leading-relaxed max-h-[75vh] overflow-y-auto">
              {infoPlatform === "discord" ? (
                <ol className="list-decimal pl-4 space-y-2">
                  <li>
                    <strong className="text-foreground">Creá el bot en Discord:</strong> entrá a{" "}
                    <span className="font-mono text-foreground">discord.com/developers/applications</span>,
                    creá una aplicación, andá a <strong className="text-foreground">Bot</strong>, copiá el{" "}
                    <strong className="text-foreground">Token</strong> y activá{" "}
                    <strong className="text-foreground">Message Content Intent</strong>.
                  </li>
                  <li>
                    <strong className="text-foreground">Invitalo a tu servidor:</strong> en{" "}
                    <strong className="text-foreground">OAuth2 → URL Generator</strong> marcá{" "}
                    <span className="font-mono text-foreground">bot</span> y permisos para leer/enviar mensajes, y abrí el enlace para sumarlo a tu servidor.
                  </li>
                  <li>
                    <strong className="text-foreground">Guardá el token en ADE:</strong> arriba en{" "}
                    <strong className="text-foreground">Secretos Cifrados</strong> guardá el token (ej:{" "}
                    <span className="font-mono text-foreground">discord_bot_token</span>) y seleccionalo acá en{" "}
                    <strong className="text-foreground">Discord Bot</strong>.
                  </li>
                  <li>
                    <strong className="text-foreground">Tu User ID autorizado:</strong> en Discord activá el{" "}
                    <em>Modo Desarrollador</em> (Ajustes → Avanzado), clic derecho en tu usuario →{" "}
                    <strong className="text-foreground">Copiar ID de usuario</strong> y pegalo en{" "}
                    <em>User IDs autorizados</em> (obligatorio por seguridad).
                  </li>
                  <li>
                    <strong className="text-foreground">Sala por defecto o canal específico:</strong> elegí una sala por defecto (o abajo en{" "}
                    <em>Vincular Chat / Canal externo</em> pegá el <strong className="text-foreground">ID del canal</strong> de Discord → clic en{" "}
                    <strong className="text-foreground">Vincular</strong>).
                  </li>
                  <li>
                    <strong className="text-foreground">Activá el servicio en el worker:</strong> marcá{" "}
                    <strong className="text-foreground">Habilitado</strong> → <strong className="text-foreground">Guardar</strong> →{" "}
                    <strong className="text-foreground">Probar token</strong>, y asegurate de tener{" "}
                    <span className="font-mono text-foreground">ADE_ENABLE_CHANNEL_BRIDGES=true</span> en tu{" "}
                    <span className="font-mono text-foreground">.env</span> (reiniciando el contenedor{" "}
                    <span className="font-mono text-foreground">worker</span>).
                  </li>
                </ol>
              ) : (
                <ol className="list-decimal pl-4 space-y-2">
                  <li>
                    <strong className="text-foreground">Creá el bot en Telegram:</strong> escribile a{" "}
                    <span className="font-mono text-foreground">@BotFather</span> el comando{" "}
                    <span className="font-mono text-foreground">/newbot</span> y copiá el token que te devuelve.
                  </li>
                  <li>
                    <strong className="text-foreground">Guardá el token en ADE:</strong> arriba en{" "}
                    <strong className="text-foreground">Secretos Cifrados</strong> guardá el token (ej:{" "}
                    <span className="font-mono text-foreground">telegram_bot_token</span>) y seleccionalo acá en{" "}
                    <strong className="text-foreground">Telegram Bot</strong>.
                  </li>
                  <li>
                    <strong className="text-foreground">Tu User ID autorizado:</strong> escribile a{" "}
                    <span className="font-mono text-foreground">@userinfobot</span> para obtener tu número de{" "}
                    <strong className="text-foreground">Id</strong> y pegalo en <em>User IDs autorizados</em> (obligatorio por seguridad).
                  </li>
                  <li>
                    <strong className="text-foreground">Sala por defecto o grupo específico:</strong> elegí una sala por defecto o vinculá el{" "}
                    <span className="font-mono text-foreground">Chat ID</span> abajo (los grupos suelen empezar con{" "}
                    <span className="font-mono text-foreground">-100...</span>).
                  </li>
                  <li>
                    <strong className="text-foreground">Activá el servicio en el worker:</strong> marcá{" "}
                    <strong className="text-foreground">Habilitado</strong> → <strong className="text-foreground">Guardar</strong> →{" "}
                    <strong className="text-foreground">Probar token</strong>, y asegurate de tener{" "}
                    <span className="font-mono text-foreground">ADE_ENABLE_CHANNEL_BRIDGES=true</span> en tu{" "}
                    <span className="font-mono text-foreground">.env</span> (reiniciando el contenedor{" "}
                    <span className="font-mono text-foreground">worker</span>).
                  </li>
                </ol>
              )}

              <div className="rounded-xl border border-border-subtle bg-elevated/70 p-3 text-[11px]">
                <strong className="text-foreground">Comandos útiles desde el chat:</strong> escribí normal o usá{" "}
                <span className="font-mono text-foreground">@coder</span> /{" "}
                <span className="font-mono text-foreground">@todos</span> para dirigir un bot, y{" "}
                <span className="font-mono text-foreground">{infoPlatform === "discord" ? "!status" : "/status"}</span>{" "}
                para ver bots y aprobaciones pendientes.
              </div>
            </div>

            <div className="flex justify-end border-t border-border-subtle px-5 py-3 bg-elevated/40">
              <button
                type="button"
                onClick={() => setInfoPlatform(null)}
                className="rounded-xl bg-accent px-4 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover cursor-pointer"
              >
                Entendido
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
