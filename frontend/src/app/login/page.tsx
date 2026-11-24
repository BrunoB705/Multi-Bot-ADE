"use client";

import { Lock, LogIn } from "lucide-react";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import { apiFetch, APP_DISPLAY_NAME } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("owner@local.ade");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await apiFetch("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      router.push("/workspace");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error de autenticación");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="min-h-screen bg-canvas flex items-center justify-center p-4 sm:p-6">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-md rounded-2xl border border-border-subtle bg-surface p-6 sm:p-8 shadow-[0_0_40px_-15px_rgba(56,189,248,0.16)] space-y-5"
      >
        <div className="space-y-1">
          <div className="inline-flex items-center gap-2 text-accent">
            <Lock className="h-4 w-4" aria-hidden="true" />
            <span className="font-mono text-xs uppercase tracking-wider">Owner Access</span>
          </div>
          <h1 className="font-mono text-2xl font-semibold text-foreground">{APP_DISPLAY_NAME}</h1>
          <p className="text-sm text-muted">Acceso privado del propietario</p>
        </div>

        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-secondary" htmlFor="email">
            Email
          </label>
          <input
            id="email"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className="w-full rounded-lg border border-border-strong bg-input px-3 py-2.5 text-sm text-foreground placeholder:text-muted focus:border-accent"
          />
        </div>

        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-secondary" htmlFor="password">
            Contraseña
          </label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            className="w-full rounded-lg border border-border-strong bg-input px-3 py-2.5 text-sm text-foreground placeholder:text-muted focus:border-accent"
          />
        </div>

        {error && (
          <p
            role="alert"
            className="rounded-lg border border-danger/35 bg-danger/10 px-3 py-2 text-xs text-red-300"
          >
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={loading}
          className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-accent-foreground hover:bg-accent-hover disabled:opacity-50 transition-colors cursor-pointer"
        >
          <LogIn className="h-4 w-4" aria-hidden="true" />
          <span>{loading ? "Ingresando..." : "Ingresar"}</span>
        </button>
      </form>
    </main>
  );
}
