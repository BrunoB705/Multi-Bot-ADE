"use client";

import { Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { apiFetch, GlobalSearchResult } from "@/lib/api";

interface GlobalSearchModalProps {
  open: boolean;
  onClose: () => void;
  onSelectResult: (result: GlobalSearchResult) => void;
}

const KIND_LABELS: Record<string, string> = {
  conversation: "Sala",
  message: "Mensaje",
  room_memory: "Memoria",
  board_note: "Board",
  worktree: "Worktree",
};

export function GlobalSearchModal({
  open,
  onClose,
  onSelectResult,
}: GlobalSearchModalProps) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<GlobalSearchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setTimeout(() => inputRef.current?.focus(), 20);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    if (!trimmed) {
      setResults([]);
      return;
    }
    const timer = setTimeout(() => {
      setLoading(true);
      void apiFetch<{ query: string; results: GlobalSearchResult[] }>(
        `/api/v1/search?q=${encodeURIComponent(trimmed)}&limit=30`
      )
        .then((res) => setResults(res.results))
        .catch(() => setResults([]))
        .finally(() => setLoading(false));
    }, 220);
    return () => clearTimeout(timer);
  }, [query, open]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Búsqueda global"
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 p-4 pt-16 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl rounded-2xl border border-border-strong bg-surface shadow-xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-border-subtle px-4 py-3">
          <Search className="h-4 w-4 text-muted shrink-0" aria-hidden="true" />
          <input
            ref={inputRef}
            aria-label="Buscar en salas, mensajes, memorias y worktrees"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
            }}
            placeholder="Buscar en salas, mensajes, decisiones, board y worktrees..."
            className="flex-1 bg-transparent text-sm text-foreground placeholder:text-muted focus:outline-none"
          />
          <button
            type="button"
            aria-label="Cerrar búsqueda"
            onClick={onClose}
            className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated cursor-pointer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="max-h-96 overflow-y-auto p-2 space-y-1">
          {loading && (
            <p className="px-3 py-4 text-center text-xs text-muted">Buscando...</p>
          )}
          {!loading && query.trim() && results.length === 0 && (
            <p className="px-3 py-6 text-center text-xs text-muted">
              No se encontraron coincidencias para &quot;{query.trim()}&quot;.
            </p>
          )}
          {!loading && !query.trim() && (
            <p className="px-3 py-6 text-center text-xs text-muted">
              Escribí una palabra clave para buscar en todos tus proyectos y salas (atajo{" "}
              <kbd className="rounded border border-border-strong bg-elevated px-1.5 py-0.5 font-mono text-[11px]">
                Ctrl+K
              </kbd>
              ).
            </p>
          )}
          {results.map((item) => (
            <button
              key={`${item.kind}-${item.id}`}
              type="button"
              onClick={() => {
                onSelectResult(item);
                onClose();
              }}
              className="w-full text-left rounded-xl px-3 py-2.5 hover:bg-elevated transition-colors cursor-pointer space-y-1"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="rounded-md border border-border-subtle bg-canvas px-1.5 py-0.5 font-mono text-[10px] uppercase text-accent shrink-0">
                    {KIND_LABELS[item.kind] || item.kind}
                  </span>
                  <span className="text-xs font-semibold text-foreground truncate">
                    {item.title}
                  </span>
                </div>
                <span className="text-[11px] text-muted shrink-0">{item.project_name}</span>
              </div>
              <p className="text-xs text-secondary line-clamp-2">{item.snippet}</p>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
