"use client";

import { Moon, Sparkles } from "lucide-react";
import { useAppTheme } from "./ThemeProvider";

export function ThemeToggle() {
  const { theme, toggleTheme } = useAppTheme();
  const isOled = theme === "oled";

  return (
    <button
      type="button"
      onClick={toggleTheme}
      aria-label={isOled ? "Cambiar a tema AI-Native" : "Cambiar a Dark Mode (OLED)"}
      aria-pressed={isOled}
      className="inline-flex items-center gap-1.5 rounded-xl border border-border-strong bg-surface px-3 py-1.5 text-xs font-medium text-foreground hover:bg-elevated transition-colors cursor-pointer"
    >
      {isOled ? (
        <>
          <Sparkles className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>AI-Native</span>
        </>
      ) : (
        <>
          <Moon className="h-3.5 w-3.5 text-accent" aria-hidden="true" />
          <span>OLED Dark</span>
        </>
      )}
    </button>
  );
}
