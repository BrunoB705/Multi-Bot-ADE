"use client";

import { AppTheme, useAppTheme } from "./ThemeProvider";

const THEME_OPTIONS: readonly {
  id: AppTheme;
  label: string;
  swatchStyle: React.CSSProperties;
}[] = [
  {
    id: "ai-native",
    label: "AI-Native (Claro)",
    swatchStyle: { background: "linear-gradient(135deg, #f5f5f7 45%, #6366f1 55%)" },
  },
  {
    id: "swiss-dark",
    label: "Minimalism & Swiss (Dark)",
    swatchStyle: { background: "linear-gradient(135deg, #111111 50%, #d4d4d8 50%)" },
  },
  {
    id: "aurora",
    label: "Aurora UI",
    swatchStyle: { background: "linear-gradient(135deg, #0080ff, #ff1493)" },
  },
];

export function ThemeToggle() {
  const { theme, setTheme } = useAppTheme();

  return (
    <div
      role="radiogroup"
      aria-label="Selector de tema"
      className="inline-flex items-center gap-1.5 rounded-full border border-border-strong bg-surface px-2 py-1"
    >
      {THEME_OPTIONS.map((opt) => {
        const selected = theme === opt.id;
        return (
          <button
            key={opt.id}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={opt.label}
            title={opt.label}
            onClick={() => setTheme(opt.id)}
            style={opt.swatchStyle}
            className={`h-5 w-5 rounded-full border transition-transform cursor-pointer ${
              selected
                ? "scale-110 border-foreground ring-2 ring-accent ring-offset-1 ring-offset-surface"
                : "border-border-strong opacity-70 hover:opacity-100"
            }`}
          />
        );
      })}
    </div>
  );
}
