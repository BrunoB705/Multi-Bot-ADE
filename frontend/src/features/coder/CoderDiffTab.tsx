"use client";

import { useEffect, useMemo, useState } from "react";
import { CodingTaskDetail, CodingTaskDiff } from "@/lib/api";

interface ParsedDiffFile {
  path: string;
  added: number;
  removed: number;
  lines: string[];
}

const MAX_RENDERED_DIFF_LINES = 1500;

function parseUnifiedDiff(diffText: string, filesChanged: string[]): ParsedDiffFile[] {
  const byPath = new Map<string, ParsedDiffFile>();
  if (diffText.trim()) {
    const rawLines = diffText.split(/\r?\n/);
    let current: ParsedDiffFile | null = null;

    for (const line of rawLines) {
      if (line.startsWith("diff --git ")) {
        const match = /^diff --git a\/(.+?) b\/(.+)$/.exec(line);
        const filePath = (match?.[2] ?? match?.[1] ?? "archivo").trim();
        current = { path: filePath, added: 0, removed: 0, lines: [line] };
        byPath.set(filePath, current);
        continue;
      }
      if (!current) {
        current = { path: "diff", added: 0, removed: 0, lines: [] };
        byPath.set("diff", current);
      }
      current.lines.push(line);
      if (line.startsWith("+") && !line.startsWith("+++")) {
        current.added += 1;
      } else if (line.startsWith("-") && !line.startsWith("---")) {
        current.removed += 1;
      }
    }
  }

  for (const fp of filesChanged) {
    if (!byPath.has(fp)) {
      byPath.set(fp, { path: fp, added: 0, removed: 0, lines: [] });
    }
  }

  return Array.from(byPath.values());
}

function formatTestDuration(ms: number | null): string | null {
  if (ms == null || !Number.isFinite(ms)) return null;
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function CoderDiffTab({
  task,
  diff,
  onOpenTestsTab,
}: {
  task: CodingTaskDetail;
  diff: CodingTaskDiff | null;
  onOpenTestsTab: () => void;
}) {
  const [selectedFilePath, setSelectedFilePath] = useState<string | null>(null);
  const [showAllDiffLines, setShowAllDiffLines] = useState(false);

  useEffect(() => {
    setSelectedFilePath(null);
    setShowAllDiffLines(false);
  }, [task.id]);

  const parsedFiles = useMemo(() => {
    const changedList = diff?.files_changed ?? task.files_changed ?? [];
    return parseUnifiedDiff(diff?.diff_text ?? "", changedList);
  }, [diff, task.files_changed]);

  useEffect(() => {
    if (parsedFiles.length === 0) {
      setSelectedFilePath(null);
      return;
    }
    setSelectedFilePath((prev) => {
      if (prev === "__all__") return prev;
      if (prev && parsedFiles.some((f) => f.path === prev)) return prev;
      return parsedFiles[0].path;
    });
  }, [parsedFiles]);

  const visibleDiffLines = useMemo(() => {
    if (selectedFilePath === "__all__") {
      return (diff?.diff_text ?? "").split(/\r?\n/);
    }
    const target = parsedFiles.find((f) => f.path === selectedFilePath);
    return target?.lines ?? [];
  }, [parsedFiles, selectedFilePath, diff]);

  return (
    <div className="flex flex-1 min-h-0 flex-col p-3 gap-2.5 overflow-hidden">
      {parsedFiles.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border-strong bg-elevated/40 p-4 text-center space-y-1">
          <p className="text-xs font-medium text-secondary">Todavía no hay cambios en el diff</p>
          <p className="text-[11px] text-muted">
            A medida que el agente edite archivos en el sandbox, aparecerán listados acá.
          </p>
        </div>
      ) : (
        <>
          <div className="max-h-40 overflow-y-auto scrollbar-thin rounded-xl border border-border-subtle bg-elevated/50 p-1.5 space-y-0.5 shrink-0">
            <button
              type="button"
              onClick={() => {
                setSelectedFilePath("__all__");
                setShowAllDiffLines(false);
              }}
              className={`flex w-full items-center justify-between rounded-lg px-2 py-1 text-left font-mono text-[11px] transition-colors cursor-pointer ${
                selectedFilePath === "__all__"
                  ? "bg-accent/15 text-foreground font-semibold"
                  : "text-secondary hover:bg-surface"
              }`}
            >
              <span>Todos los archivos ({parsedFiles.length})</span>
            </button>
            {parsedFiles.map((file) => {
              const active = selectedFilePath === file.path;
              return (
                <button
                  key={file.path}
                  type="button"
                  onClick={() => {
                    setSelectedFilePath(file.path);
                    setShowAllDiffLines(false);
                  }}
                  title={file.path}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1 text-left font-mono text-[11px] transition-colors cursor-pointer ${
                    active
                      ? "bg-accent/15 text-foreground font-semibold"
                      : "text-secondary hover:bg-surface"
                  }`}
                >
                  <span className="truncate">{file.path}</span>
                  <span className="shrink-0 tabular-nums text-[10px]">
                    {file.added > 0 && (
                      <span className="text-emerald-600 dark:text-emerald-400">+{file.added}</span>
                    )}
                    {file.added > 0 && file.removed > 0 && " "}
                    {file.removed > 0 && (
                      <span className="text-red-600 dark:text-red-400">-{file.removed}</span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="flex-1 min-h-0 overflow-auto scrollbar-thin rounded-xl border border-border-subtle bg-elevated/80 font-mono text-[11px] leading-relaxed">
            {visibleDiffLines.length === 0 ? (
              <p className="p-3 text-muted font-sans text-xs">
                Archivo sin diff textual (puede ser binario o vacío).
              </p>
            ) : (
              <div className="min-w-max py-1.5">
                {(showAllDiffLines
                  ? visibleDiffLines
                  : visibleDiffLines.slice(0, MAX_RENDERED_DIFF_LINES)
                ).map((line, idx) => {
                  let lineCls = "text-secondary";
                  if (line.startsWith("+") && !line.startsWith("+++")) {
                    lineCls = "bg-emerald-500/14 text-emerald-700 dark:text-emerald-300";
                  } else if (line.startsWith("-") && !line.startsWith("---")) {
                    lineCls = "bg-red-500/14 text-red-700 dark:text-red-300";
                  } else if (line.startsWith("@@")) {
                    lineCls = "bg-accent/10 text-accent font-semibold";
                  } else if (
                    line.startsWith("diff --git") ||
                    line.startsWith("index ") ||
                    line.startsWith("---") ||
                    line.startsWith("+++")
                  ) {
                    lineCls = "text-muted";
                  }
                  return (
                    <div key={idx} className={`px-2.5 whitespace-pre ${lineCls}`}>
                      {line || " "}
                    </div>
                  );
                })}
                {!showAllDiffLines && visibleDiffLines.length > MAX_RENDERED_DIFF_LINES && (
                  <div className="p-2.5 border-t border-border-subtle font-sans text-xs text-muted flex items-center justify-between">
                    <span>
                      Mostrando {MAX_RENDERED_DIFF_LINES} de {visibleDiffLines.length} líneas
                    </span>
                    <button
                      type="button"
                      onClick={() => setShowAllDiffLines(true)}
                      className="rounded-lg border border-border-strong bg-surface px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-elevated cursor-pointer"
                    >
                      Mostrar todo
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </>
      )}

      {task.last_test_status !== "none" && (
        <button
          type="button"
          onClick={onOpenTestsTab}
          className={`shrink-0 flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-left text-[11px] transition-colors cursor-pointer ${
            task.last_test_status === "passed"
              ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
              : task.last_test_status === "failed"
                ? "border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300"
                : "border-blue-500/35 bg-blue-500/10 text-blue-700 dark:text-blue-300"
          }`}
        >
          <span className="truncate">
            Último test: <strong className="font-mono">{task.test_command || "tests"}</strong> ·{" "}
            {task.last_test_status === "passed"
              ? "OK"
              : task.last_test_status === "failed"
                ? "Falló"
                : "Corriendo…"}
          </span>
          {formatTestDuration(task.last_test_duration_ms) && (
            <span className="shrink-0 opacity-80">
              ({formatTestDuration(task.last_test_duration_ms)})
            </span>
          )}
        </button>
      )}
    </div>
  );
}
