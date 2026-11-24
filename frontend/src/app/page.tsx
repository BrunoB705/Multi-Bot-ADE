import { ArrowRight, Bot, Lock, ShieldCheck } from "lucide-react";
import Link from "next/link";

const APP_NAME = process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-canvas flex items-center justify-center p-4 sm:p-6">
      <div className="max-w-xl w-full rounded-2xl border border-border-subtle bg-surface p-6 sm:p-8 shadow-[0_0_40px_-15px_rgba(56,189,248,0.18)]">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-accent/10 px-3 py-1 font-mono text-xs font-medium text-accent border border-accent/25">
          <Bot className="h-3.5 w-3.5" aria-hidden="true" />
          Entorno Operativo Multi-Agente
        </span>

        <h1 className="mt-4 font-mono text-2xl sm:text-3xl font-semibold tracking-tight text-foreground">
          {APP_NAME}
        </h1>
        <p className="mt-2.5 text-sm text-secondary leading-relaxed">
          Coordiná agentes persistentes con contextos aislados, ejecuciones asíncronas verificables
          y herramientas gobernadas por aprobaciones humanas.
        </p>

        <div className="mt-5 flex items-center gap-2 text-xs text-muted">
          <ShieldCheck className="h-4 w-4 text-success shrink-0" aria-hidden="true" />
          <span>Permisos granulares deny-by-default y auditoría en tiempo real.</span>
        </div>

        <div className="mt-6 flex flex-wrap gap-3">
          <Link
            href="/workspace"
            className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
          >
            <span>Abrir Workspace</span>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </Link>
          <Link
            href="/login"
            className="inline-flex items-center gap-2 rounded-lg border border-border-strong bg-elevated px-4 py-2.5 text-sm font-medium text-foreground hover:bg-surface transition-colors cursor-pointer"
          >
            <Lock className="h-4 w-4 text-muted" aria-hidden="true" />
            <span>Iniciar Sesión</span>
          </Link>
        </div>
      </div>
    </main>
  );
}
