import Link from "next/link";

const APP_NAME = process.env.NEXT_PUBLIC_APP_DISPLAY_NAME || "Multi-Bot ADE";

export default function HomePage() {
  return (
    <main className="min-h-screen flex items-center justify-center p-6">
      <div className="max-w-xl w-full rounded-2xl border border-slate-800 bg-slate-900/70 p-8 shadow-xl">
        <span className="inline-flex items-center rounded-full bg-sky-500/10 px-3 py-1 text-xs font-medium text-sky-400 border border-sky-500/20">
          Entorno Operativo Multi-Agente
        </span>
        <h1 className="mt-4 text-3xl font-semibold tracking-tight text-slate-100">
          {APP_NAME}
        </h1>
        <p className="mt-2 text-sm text-slate-400 leading-relaxed">
          Coordiná agentes persistentes con contextos aislados, ejecuciones asíncronas verificables
          y herramientas gobernadas por aprobaciones humanas.
        </p>
        <div className="mt-6 flex gap-3">
          <Link
            href="/workspace"
            className="rounded-lg bg-sky-500 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-sky-400 transition"
          >
            Abrir Workspace
          </Link>
          <Link
            href="/login"
            className="rounded-lg border border-slate-700 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800 transition"
          >
            Iniciar Sesión
          </Link>
        </div>
      </div>
    </main>
  );
}
