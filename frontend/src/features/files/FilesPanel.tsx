"use client";

import {
  ArrowLeft,
  Code2,
  Download,
  Eye,
  FileCode2,
  FileText,
  FolderOpen,
  Maximize2,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ChatMarkdown } from "@/components/ChatMarkdown";
import { useDialog } from "@/components/ThemedDialog";
import {
  API_URL,
  apiFetch,
  SandboxFileContent,
  SandboxFileItem,
} from "@/lib/api";

interface FilesPanelProps {
  projectId: string;
  compact?: boolean;
  onError: (msg: string | null) => void;
  onCountChange?: (count: number) => void;
}

type FileFilterKind = "all" | "instructions" | "reports" | "md" | "html";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatModifiedDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function isMarkdownExt(ext: string): boolean {
  return ext === ".md" || ext === ".markdown";
}

function isHtmlExt(ext: string): boolean {
  return ext === ".html" || ext === ".htm";
}

function withExternalLinksInNewTab(html: string): string {
  return html.replace(
    /<a\b([^>]*\bhref\s*=\s*["']https?:\/\/[^"']*["'][^>]*)>/gi,
    (match, attrs) =>
      /\btarget\s*=/i.test(attrs)
        ? match
        : `<a${attrs} target="_blank" rel="noopener noreferrer">`
  );
}

function attachIframeScrollGuard(iframe: HTMLIFrameElement): void {
  const win = iframe.contentWindow;
  const doc = iframe.contentDocument;
  if (!win || !doc) return;

  let savedScrollX = 0;
  let savedScrollY = 0;
  let hasSavedScroll = false;
  let clearTimer: number | null = null;
  let activeCleanup: (() => void) | null = null;

  const isCloseHash = (hash: string): boolean => {
    const h = hash.trim().toLowerCase();
    if (
      h === "" ||
      h === "#" ||
      h === "#_" ||
      h === "#top" ||
      h === "#close" ||
      h === "#cerrar" ||
      h === "#none" ||
      h === "#exit"
    ) {
      return true;
    }
    const targetId = h.startsWith("#") ? h.slice(1) : h;
    return Boolean(targetId && !doc.getElementById(targetId));
  };

  const restoreScroll = () => {
    if (!hasSavedScroll) return;
    if (activeCleanup) {
      activeCleanup();
      activeCleanup = null;
    }
    if (clearTimer !== null) {
      window.clearTimeout(clearTimer);
      clearTimer = null;
    }

    const targetX = savedScrollX;
    const targetY = savedScrollY;
    const prevBehavior = doc.documentElement.style.scrollBehavior;
    doc.documentElement.style.scrollBehavior = "auto";

    const snap = () => {
      win.scrollTo({ left: targetX, top: targetY, behavior: "instant" as ScrollBehavior });
    };
    const onScrollGuard = () => {
      if (win.scrollX !== targetX || win.scrollY !== targetY) {
        snap();
      }
    };
    const releaseOnUserInput = () => {
      cleanup(true);
    };
    const cleanup = (resetSaved: boolean) => {
      win.removeEventListener("scroll", onScrollGuard);
      win.removeEventListener("wheel", releaseOnUserInput);
      win.removeEventListener("touchstart", releaseOnUserInput);
      doc.removeEventListener("keydown", releaseOnUserInput);
      doc.documentElement.style.scrollBehavior = prevBehavior;
      if (clearTimer !== null) {
        window.clearTimeout(clearTimer);
        clearTimer = null;
      }
      if (resetSaved) {
        hasSavedScroll = false;
      }
      activeCleanup = null;
    };

    activeCleanup = () => cleanup(false);
    win.addEventListener("scroll", onScrollGuard, { passive: true });
    win.addEventListener("wheel", releaseOnUserInput, { passive: true, once: true });
    win.addEventListener("touchstart", releaseOnUserInput, { passive: true, once: true });
    doc.addEventListener("keydown", releaseOnUserInput, { once: true });

    snap();
    win.requestAnimationFrame(() => {
      snap();
      window.setTimeout(snap, 0);
      window.setTimeout(snap, 80);
    });

    clearTimer = window.setTimeout(() => cleanup(true), 250);
  };

  doc.addEventListener(
    "pointerdown",
    (e) => {
      const target = e.target as Element | null;
      const anchor = target?.closest("a[href^='#']") as HTMLAnchorElement | null;
      if (!anchor) return;
      const href = (anchor.getAttribute("href") || "").trim();
      if (!isCloseHash(href) && !doc.querySelector(":target")) {
        savedScrollX = win.scrollX;
        savedScrollY = win.scrollY;
        hasSavedScroll = true;
      }
    },
    true
  );

  doc.addEventListener(
    "click",
    (e) => {
      const target = e.target as Element | null;
      const anchor = target?.closest("a[href^='#']") as HTMLAnchorElement | null;
      if (anchor) {
        const href = (anchor.getAttribute("href") || "").trim();
        if (isCloseHash(href) && hasSavedScroll) {
          e.preventDefault();
          win.location.hash = "#_";
          restoreScroll();
        }
        return;
      }

      const activeTarget = doc.querySelector(":target");
      if (!activeTarget) return;
      const style = win.getComputedStyle(activeTarget);
      const isFixedImageLightbox =
        style.position === "fixed" &&
        (activeTarget.tagName === "IMG" || activeTarget.querySelector("img") !== null);
      if (!isFixedImageLightbox) return;

      const clickedImg = target?.closest("img");
      const clickedExternalLink = target?.closest("a[href]");
      if (!clickedImg && !clickedExternalLink) {
        e.preventDefault();
        win.location.hash = "#_";
        restoreScroll();
      }
    },
    true
  );

  win.addEventListener("hashchange", () => {
    if (isCloseHash(win.location.hash) && hasSavedScroll) {
      restoreScroll();
    }
  });
}

export function FilesPanel({
  projectId,
  compact = false,
  onError,
  onCountChange,
}: FilesPanelProps) {
  const { confirm } = useDialog();
  const [files, setFiles] = useState<SandboxFileItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [filterKind, setFilterKind] = useState<FileFilterKind>("all");

  const [selectedFile, setSelectedFile] = useState<SandboxFileItem | null>(null);
  const [preview, setPreview] = useState<SandboxFileContent | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"rendered" | "raw">("rendered");
  const [expandedModal, setExpandedModal] = useState(false);

  const loadFiles = useCallback(async () => {
    setLoading(true);
    try {
      const list = await apiFetch<SandboxFileItem[]>(`/api/v1/projects/${projectId}/files`);
      setFiles(list);
      onCountChange?.(list.length);
      setSelectedFile((prev) => (prev ? list.find((f) => f.path === prev.path) || null : null));
    } catch (err) {
      onError(err instanceof Error ? err.message : "Error al cargar archivos");
    } finally {
      setLoading(false);
    }
  }, [projectId, onError, onCountChange]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  const htmlBlobUrl = useMemo(() => {
    if (!preview || !isHtmlExt(preview.extension)) return null;
    const htmlWithTargets = withExternalLinksInNewTab(preview.content);
    const blob = new Blob([htmlWithTargets], { type: "text/html;charset=utf-8" });
    return URL.createObjectURL(blob);
  }, [preview]);

  useEffect(() => {
    return () => {
      if (htmlBlobUrl) URL.revokeObjectURL(htmlBlobUrl);
    };
  }, [htmlBlobUrl]);

  useEffect(() => {
    if (!expandedModal) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setExpandedModal(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [expandedModal]);

  const openPreview = useCallback(
    async (file: SandboxFileItem) => {
      setSelectedFile(file);
      setPreview(null);
      setPreviewError(null);
      setViewMode("rendered");
      if (!file.previewable) return;
      setLoadingPreview(true);
      try {
        const data = await apiFetch<SandboxFileContent>(
          `/api/v1/projects/${projectId}/files/content?path=${encodeURIComponent(file.path)}`
        );
        setPreview(data);
      } catch (err) {
        setPreviewError(
          err instanceof Error ? err.message : "No se pudo previsualizar el archivo"
        );
      } finally {
        setLoadingPreview(false);
      }
    },
    [projectId]
  );

  async function handleDownload(file: SandboxFileItem) {
    onError(null);
    try {
      const res = await fetch(
        `${API_URL}/api/v1/projects/${projectId}/files/download?path=${encodeURIComponent(
          file.path
        )}`,
        { credentials: "include" }
      );
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.name;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo descargar el archivo");
    }
  }

  async function handleDelete(file: SandboxFileItem) {
    const ok = await confirm({
      title: "Eliminar archivo",
      message: `¿Eliminar "${file.path}"? Esta acción no se puede deshacer.`,
      confirmLabel: "Eliminar",
      destructive: true,
    });
    if (!ok) return;
    onError(null);
    try {
      await apiFetch(
        `/api/v1/projects/${projectId}/files?path=${encodeURIComponent(file.path)}`,
        { method: "DELETE" }
      );
      if (selectedFile?.path === file.path) {
        setSelectedFile(null);
        setPreview(null);
        setPreviewError(null);
      }
      await loadFiles();
    } catch (err) {
      onError(err instanceof Error ? err.message : "No se pudo eliminar el archivo");
    }
  }

  const isInstructionFile = (f: SandboxFileItem): boolean =>
    Boolean(f.is_instruction || f.path.startsWith("instrucciones/"));

  const visibleFiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return files.filter((f) => {
      if (filterKind === "instructions" && !isInstructionFile(f)) return false;
      if (filterKind === "reports" && !f.is_report) return false;
      if (filterKind === "md" && !isMarkdownExt(f.extension)) return false;
      if (filterKind === "html" && !isHtmlExt(f.extension)) return false;
      if (q && !f.path.toLowerCase().includes(q) && !f.name.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [files, filterKind, searchQuery]);

  const showListPane = !compact || !selectedFile;
  const showPreviewPane = Boolean(selectedFile);

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Barra superior de filtros */}
      <div className="shrink-0 border-b border-border-subtle bg-surface/60 px-3.5 py-2.5 space-y-2">
        <div className="flex items-center gap-2">
          <div className="relative flex-1 min-w-0">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted"
              aria-hidden="true"
            />
            <input
              aria-label="Buscar archivo o reporte"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Buscar archivo o reporte..."
              className="w-full rounded-xl border border-border-strong bg-input pl-8 pr-3 py-1.5 text-xs text-foreground placeholder:text-muted focus:border-accent"
            />
          </div>
          <button
            type="button"
            aria-label="Actualizar archivos"
            title="Actualizar lista de archivos"
            onClick={() => void loadFiles()}
            disabled={loading}
            className="inline-flex items-center justify-center rounded-xl border border-border-strong bg-surface p-1.5 text-secondary hover:text-foreground hover:bg-elevated transition-colors cursor-pointer disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {(
            [
              { id: "all", label: `Todos (${files.length})` },
              {
                id: "instructions",
                label: `Instrucciones (${files.filter(isInstructionFile).length})`,
              },
              {
                id: "reports",
                label: `Reportes (${files.filter((f) => f.is_report).length})`,
              },
              { id: "md", label: ".md" },
              { id: "html", label: ".html" },
            ] as const
          ).map((pill) => (
            <button
              key={pill.id}
              type="button"
              onClick={() => setFilterKind(pill.id)}
              className={`rounded-full px-2.5 py-0.5 text-[11px] transition-colors cursor-pointer ${
                filterKind === pill.id
                  ? "bg-elevated text-foreground font-semibold border border-border-strong"
                  : "text-muted hover:text-foreground hover:bg-surface"
              }`}
            >
              {pill.label}
            </button>
          ))}
        </div>
      </div>

      {/* Cuerpo principal: lista y visor */}
      <div
        className={`flex-1 min-h-0 flex ${
          !compact && showPreviewPane ? "flex-row" : "flex-col"
        } overflow-hidden`}
      >
        {showListPane && (
          <div
            className={`overflow-y-auto scrollbar-thin p-3 space-y-1.5 ${
              !compact && showPreviewPane
                ? "w-[235px] shrink-0 border-r border-border-subtle"
                : "flex-1"
            }`}
          >
            {visibleFiles.length === 0 ? (
              <div className="rounded-2xl border border-border-subtle bg-surface/60 p-4 text-center space-y-1.5">
                <FolderOpen className="h-5 w-5 text-muted mx-auto" aria-hidden="true" />
                <p className="text-xs font-medium text-secondary">
                  {files.length === 0
                    ? "Todavía no hay archivos ni reportes"
                    : "Ningún archivo coincide con el filtro"}
                </p>
                <p className="text-[11px] text-muted leading-relaxed">
                  Los reportes `.md` o `.html` que generen los agentes (por ejemplo desde
                  rutinas con `sandbox.write_report` o `sandbox.write_file`) aparecen acá.
                </p>
              </div>
            ) : (
              visibleFiles.map((file) => {
                const isSelected = selectedFile?.path === file.path;
                const Icon = isHtmlExt(file.extension) ? FileCode2 : FileText;
                return (
                  <div
                    key={file.path}
                    className={`group rounded-xl border transition-colors ${
                      isSelected
                        ? "border-accent/60 bg-elevated"
                        : "border-border-subtle bg-surface hover:border-border-strong"
                    }`}
                  >
                    <div className="flex items-start gap-2 p-2.5">
                      <button
                        type="button"
                        onClick={() => void openPreview(file)}
                        className="flex-1 min-w-0 flex items-start gap-2 text-left cursor-pointer"
                      >
                        <Icon
                          className="h-4 w-4 text-accent shrink-0 mt-0.5"
                          aria-hidden="true"
                        />
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <p className="text-xs font-medium text-foreground truncate">
                            {file.name}
                          </p>
                          <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
                            {file.directory && (
                              <span className="rounded bg-canvas px-1.5 py-0.25 font-mono text-secondary truncate max-w-[140px]">
                                {file.directory}/
                              </span>
                            )}
                            <span className="font-mono">{formatBytes(file.size_bytes)}</span>
                            <span>· {formatModifiedDate(file.modified_at)}</span>
                          </div>
                        </div>
                      </button>

                      <div className="flex items-center gap-0.5 shrink-0">
                        <button
                          type="button"
                          aria-label={`Descargar ${file.name}`}
                          title="Descargar"
                          onClick={() => void handleDownload(file)}
                          className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-canvas transition-colors cursor-pointer"
                        >
                          <Download className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          aria-label={`Eliminar ${file.name}`}
                          title="Eliminar"
                          onClick={() => void handleDelete(file)}
                          className="rounded-lg p-1 text-muted hover:text-red-500 hover:bg-red-500/10 transition-colors cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}

        {showPreviewPane && selectedFile && (
          <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden bg-canvas/20">
            <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle bg-surface px-3.5 py-2">
              <div className="flex items-center gap-2 min-w-0">
                <button
                  type="button"
                  aria-label="Volver a la lista de archivos"
                  title="Cerrar vista previa"
                  onClick={() => {
                    setSelectedFile(null);
                    setPreview(null);
                    setPreviewError(null);
                  }}
                  className="rounded-lg p-1 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer shrink-0"
                >
                  <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <span
                  title={selectedFile.path}
                  className="font-mono text-[11px] font-medium text-foreground truncate"
                >
                  {selectedFile.path}
                </span>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                {(isMarkdownExt(selectedFile.extension) ||
                  isHtmlExt(selectedFile.extension)) && (
                  <button
                    type="button"
                    onClick={() =>
                      setViewMode((prev) => (prev === "rendered" ? "raw" : "rendered"))
                    }
                    className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2 py-1 text-[11px] font-medium text-foreground hover:bg-surface transition-colors cursor-pointer"
                  >
                    {viewMode === "rendered" ? (
                      <>
                        <Code2 className="h-3 w-3" aria-hidden="true" />
                        <span>Código</span>
                      </>
                    ) : (
                      <>
                        <Eye className="h-3 w-3" aria-hidden="true" />
                        <span>Vista previa</span>
                      </>
                    )}
                  </button>
                )}
                <button
                  type="button"
                  aria-label="Expandir vista previa"
                  title="Abrir en grande"
                  onClick={() => setExpandedModal(true)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2 py-1 text-[11px] font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  <Maximize2 className="h-3 w-3" aria-hidden="true" />
                  <span>Expandir</span>
                </button>
                <button
                  type="button"
                  aria-label={`Descargar ${selectedFile.name}`}
                  onClick={() => void handleDownload(selectedFile)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2 py-1 text-[11px] font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  <Download className="h-3 w-3" aria-hidden="true" />
                  <span>Descargar</span>
                </button>
                <button
                  type="button"
                  aria-label={`Eliminar ${selectedFile.name}`}
                  onClick={() => void handleDelete(selectedFile)}
                  className="inline-flex items-center gap-1 rounded-lg border border-red-300/60 dark:border-red-500/40 bg-red-500/10 px-2 py-1 text-[11px] font-medium text-red-700 dark:text-red-300 hover:bg-red-500/20 transition-colors cursor-pointer"
                >
                  <Trash2 className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-3.5">
              {!selectedFile.previewable ? (
                <div className="rounded-xl border border-border-subtle bg-surface p-4 text-xs text-secondary space-y-2">
                  <p>
                    Vista previa no disponible para archivos{" "}
                    <span className="font-mono">{selectedFile.extension || "binarios"}</span>.
                  </p>
                  <button
                    type="button"
                    onClick={() => void handleDownload(selectedFile)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-accent px-3 py-1.5 text-xs font-semibold text-accent-foreground hover:bg-accent-hover transition-colors cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Descargar archivo</span>
                  </button>
                </div>
              ) : loadingPreview ? (
                <p className="text-xs text-muted">Cargando vista previa...</p>
              ) : previewError ? (
                <p className="rounded-xl border border-red-300/60 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300">
                  {previewError}
                </p>
              ) : preview ? (
                <div className="space-y-2.5">
                  {preview.truncated && (
                    <p className="rounded-xl border border-amber-300/60 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-800 dark:text-amber-300">
                      Vista previa truncada a los primeros 512 KB. Descargá el archivo para
                      verlo completo.
                    </p>
                  )}

                  {isMarkdownExt(preview.extension) && viewMode === "rendered" ? (
                    <div className="rounded-xl border border-border-subtle bg-surface p-4 text-xs">
                      <ChatMarkdown content={preview.content} />
                    </div>
                  ) : isHtmlExt(preview.extension) && viewMode === "rendered" && htmlBlobUrl ? (
                    <iframe
                      title={preview.name}
                      sandbox="allow-popups allow-popups-to-escape-sandbox allow-same-origin"
                      src={htmlBlobUrl}
                      onLoad={(e) => attachIframeScrollGuard(e.currentTarget)}
                      className="w-full h-[460px] rounded-xl border border-border-subtle bg-white"
                    />
                  ) : (
                    <pre className="rounded-xl border border-border-subtle bg-surface p-3.5 font-mono text-[11px] text-secondary overflow-x-auto whitespace-pre-wrap break-words leading-relaxed">
                      {preview.content}
                    </pre>
                  )}
                </div>
              ) : null}
            </div>
          </div>
        )}
      </div>

      {expandedModal && selectedFile && (
        <div
          data-dialog-overlay="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-2 sm:p-3"
          onClick={() => setExpandedModal(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`Vista ampliada de ${selectedFile.name}`}
            onClick={(e) => e.stopPropagation()}
            className="w-[96vw] max-w-[1600px] h-[94vh] flex flex-col rounded-2xl border border-border-strong bg-elevated shadow-2xl overflow-hidden text-foreground"
          >
            <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle bg-surface px-4 py-3">
              <div className="min-w-0">
                <p className="text-xs font-semibold text-foreground truncate">
                  {selectedFile.name}
                </p>
                <p className="font-mono text-[11px] text-muted truncate">{selectedFile.path}</p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                {(isMarkdownExt(selectedFile.extension) ||
                  isHtmlExt(selectedFile.extension)) && (
                  <button
                    type="button"
                    onClick={() =>
                      setViewMode((prev) => (prev === "rendered" ? "raw" : "rendered"))
                    }
                    className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-surface transition-colors cursor-pointer"
                  >
                    {viewMode === "rendered" ? (
                      <>
                        <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Código</span>
                      </>
                    ) : (
                      <>
                        <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Vista previa</span>
                      </>
                    )}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => void handleDownload(selectedFile)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Descargar</span>
                </button>
                <button
                  type="button"
                  aria-label="Cerrar vista ampliada"
                  onClick={() => setExpandedModal(false)}
                  className="rounded-lg p-1.5 text-muted hover:text-foreground hover:bg-elevated transition-colors cursor-pointer"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-2 sm:p-4 bg-canvas/30">
              {!selectedFile.previewable ? (
                <p className="text-xs text-secondary">
                  Vista previa no disponible para archivos{" "}
                  <span className="font-mono">{selectedFile.extension || "binarios"}</span>.
                </p>
              ) : loadingPreview ? (
                <p className="text-xs text-muted">Cargando vista previa...</p>
              ) : previewError ? (
                <p className="rounded-xl border border-red-300/60 bg-red-500/10 p-3 text-xs text-red-700 dark:text-red-300">
                  {previewError}
                </p>
              ) : preview ? (
                isMarkdownExt(preview.extension) && viewMode === "rendered" ? (
                  <div className="max-w-5xl mx-auto rounded-2xl border border-border-subtle bg-surface p-6 text-sm">
                    <ChatMarkdown content={preview.content} />
                  </div>
                ) : isHtmlExt(preview.extension) && viewMode === "rendered" && htmlBlobUrl ? (
                  <iframe
                    title={`${preview.name} (ampliado)`}
                    sandbox="allow-popups allow-popups-to-escape-sandbox allow-same-origin"
                    src={htmlBlobUrl}
                    onLoad={(e) => attachIframeScrollGuard(e.currentTarget)}
                    className="w-full h-full min-h-[80vh] rounded-xl border border-border-subtle bg-white"
                  />
                ) : (
                  <pre className="rounded-xl border border-border-subtle bg-surface p-4 font-mono text-xs text-secondary overflow-x-auto whitespace-pre-wrap break-words leading-relaxed">
                    {preview.content}
                  </pre>
                )
              ) : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
