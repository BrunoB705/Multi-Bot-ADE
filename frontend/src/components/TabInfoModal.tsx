"use client";

import { Info, X } from "lucide-react";
import { useEffect } from "react";

export type WorkspaceTabId =
  | "chat"
  | "coder"
  | "workflows"
  | "pending"
  | "board"
  | "memory"
  | "activity"
  | "files"
  | "browser"
  | "voice"
  | "routines"
  | "settings";

export interface TabInfoContent {
  title: string;
  summary: string;
  bullets: string[];
}

export const TAB_INFO_MAP: Record<WorkspaceTabId, TabInfoContent> = {
  chat: {
    title: "Chat",
    summary:
      "Conversá en tiempo real con un agente (1:1) o coordiná varios agentes en una sala grupal usando menciones @slug.",
    bullets: [
      "En salas grupales podés dirigir turnos mencionando @agente o definiendo un coordinador.",
      "Usá el botón Responder junto al nombre de un bot para pre-llenar su @slug en el mensaje.",
      "Podés detener corridas activas en cualquier momento desde el indicador de escritura.",
    ],
  },
  coder: {
    title: "Modo Coder",
    summary:
      "Orquestador de tareas de código con git worktrees aislados, ejecución CLI en vivo, revisión de diffs y suite de tests.",
    bullets: [
      "Creá tareas asignando un agente CLI, repositorio local y rama base para trabajar en un worktree aislado.",
      "Seguí los pasos y streaming en vivo, redirigí con nuevas instrucciones o escalá con handoff a otro agente.",
      "Inspeccioná el diff completo, ejecutá tests y publicá la rama o descartá el worktree al finalizar.",
    ],
  },
  workflows: {
    title: "Flujos de Trabajo",
    summary:
      "Editor visual basado en nodos sobre lienzo para conectar activadores, agentes, condiciones, aprobaciones humanas, salidas y notas adhesivas.",
    bullets: [
      "Empezá desde una plantilla predefinida o abrí un lienzo en blanco y arrastrá cajas conectándolas por sus puertos.",
      "Probá un nodo aislado con 'Ejecutar paso' o corré el flujo completo con seguimiento en vivo.",
      "Pausá o activá la programación periódica desde la barra superior y aprobá pasos desde la Bandeja Activa.",
    ],
  },
  pending: {
    title: "Pending & Tasks",
    summary:
      "Bandeja de intervención humana y gestión de tareas operativas del proyecto.",
    bullets: [
      "Aprobá o rechazá acciones de riesgo medio/alto antes de que un agente las ejecute.",
      "Respondé preguntas puntuales cuando un agente queda pausado esperando tu input.",
      "Creá y seguí el estado de las tareas operativas asignadas al equipo.",
    ],
  },
  board: {
    title: "Board",
    summary:
      "Tablero compartido de notas pasivas para documentar hallazgos, decisiones, bloqueos y avances del proyecto.",
    bullets: [
      "Clasificá notas como Finding, Decision, Blocker o Progress y filtralas por tipo.",
      "Las notas son informativas (no disparan corridas) y sirven como contexto compartido para todos los agentes.",
    ],
  },
  memory: {
    title: "Memory",
    summary:
      "Memoria persistente por agente y revisión de hechos propuestos automáticamente durante las conversaciones.",
    bullets: [
      "Revisá, editá, aprobá o rechazá recuerdos propuestos por los agentes antes de incorporarlos.",
      "Consultá el resumen de continuidad y las reglas privadas guardadas de cada agente.",
    ],
  },
  activity: {
    title: "Activity & Metrics",
    summary:
      "Observabilidad completa de corridas, delegaciones entre agentes, consumo de tokens y ejecución de herramientas.",
    bullets: [
      "Visualizá métricas agregadas: corridas completadas, fallidas, delegadas, tokens y duración promedio.",
      "Inspeccioná la traza de cada ejecución, sus tool calls y cancelá corridas en curso si es necesario.",
    ],
  },
  files: {
    title: "Archivos y Reportes",
    summary:
      "Visor de archivos y reportes generados por los agentes en el sandbox (especialmente desde rutinas o comandos).",
    bullets: [
      "Previsualizá reportes .md renderizados, páginas .html en iframe aislado o su código fuente.",
      "Descargá cualquier archivo generado o eliminá reportes antiguos directamente desde el panel.",
    ],
  },
  browser: {
    title: "Browser en Vivo",
    summary:
      "Inspección en vivo de la sesión Playwright MCP usada por tus agentes (captura de pantalla, URL activa y snapshot).",
    bullets: [
      "Activá Auto (4s) para seguir la navegación mientras un bot opera la web.",
      "Usá Reiniciar para cerrar y destrabar la sesión del navegador si quedó bloqueada.",
    ],
  },
  voice: {
    title: "Voice",
    summary:
      "Sesiones de voz en vivo con los agentes del proyecto integradas sobre salas de conversación.",
    bullets: [
      "Iniciá o finalizá llamadas de voz vinculadas a una conversación existente.",
      "Controlá qué agentes participan y quién tiene el turno activo de voz.",
    ],
  },
  routines: {
    title: "Routines",
    summary:
      "Automatizaciones periódicas que ejecutan instrucciones con un agente según un intervalo definido.",
    bullets: [
      "Programá tareas recurrentes (chequeos, resúmenes, monitoreo) con límites de fallos consecutivos.",
      "Habilitá, pausá o dispará rutinas manualmente y revisá su último estado.",
    ],
  },
  settings: {
    title: "Settings",
    summary:
      "Configuración técnica del proyecto: secretos cifrados, proveedores LLM, servidores MCP, permisos y perfiles de agentes.",
    bullets: [
      "Cargá credenciales cifradas, conectá proveedores OpenAI-compatible/OpenCode y descubrí tools MCP.",
      "Editá modelo, instrucciones, presupuesto diario y asigná rápidamente herramientas con el checklist por agente.",
    ],
  },
};

interface TabInfoModalProps {
  tabId: WorkspaceTabId | null;
  onClose: () => void;
}

export function TabInfoModal({ tabId, onClose }: TabInfoModalProps) {
  useEffect(() => {
    if (!tabId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tabId, onClose]);

  if (!tabId) return null;
  const info = TAB_INFO_MAP[tabId];

  return (
    <div
      data-dialog-overlay="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="tab-info-modal-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-2xl border border-border-strong bg-elevated p-5 shadow-2xl space-y-4 text-foreground"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-accent/15 text-accent shrink-0">
              <Info className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <p className="text-[11px] font-medium uppercase tracking-wider text-muted">
                Información de la sección
              </p>
              <h2 id="tab-info-modal-title" className="text-sm font-semibold text-foreground">
                {info.title}
              </h2>
            </div>
          </div>
          <button
            type="button"
            aria-label="Cerrar información"
            onClick={onClose}
            className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-surface transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <p className="text-xs text-secondary leading-relaxed">{info.summary}</p>

        <ul className="space-y-1.5 text-xs text-secondary list-disc pl-4">
          {info.bullets.map((bullet) => (
            <li key={bullet} className="leading-relaxed">
              {bullet}
            </li>
          ))}
        </ul>

        <div className="flex justify-end pt-1">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl bg-accent px-4 py-2 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            Entendido
          </button>
        </div>
      </div>
    </div>
  );
}
