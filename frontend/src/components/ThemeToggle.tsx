"use client";

import { Sparkles, Sun } from "lucide-react";
import { useAppTheme } from "./ThemeProvider";

export function ThemeToggle() {
  const { theme, toggleTheme } = useAppTheme();
  const isAurora = theme === "aurora";

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={isAurora ? "Cambiar a tema AI-Native" : "Cambiar a tema Aurora UI"}
      aria-pressed={isAurora}
      className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
    >
      {isAurora ? (
        <>
          <Sun className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>AI-Native</span>
        </>
      ) : (
        <>
          <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>Aurora UI</span>
        </>
      )}
    </button>
  );
}
