"use client";

import { createContext, useContext, useEffect, useState } from "react";

export type AppTheme = "ai-native" | "swiss-dark" | "aurora";

interface ThemeContextValue {
  theme: AppTheme;
  setTheme: (theme: AppTheme) => void;
}

const STORAGE_KEY = "ade-ui-theme";

const ThemeContext = createContext<ThemeContextValue>({
  theme: "ai-native",
  setTheme: () => {},
});

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<AppTheme>("ai-native");

  useEffect(() => {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    const initial: AppTheme =
      saved === "swiss-dark" || saved === "aurora" ? saved : "ai-native";
    setThemeState(initial);
    document.documentElement.dataset.theme = initial;
  }, []);

  function setTheme(next: AppTheme) {
    setThemeState(next);
    document.documentElement.dataset.theme = next;
    window.localStorage.setItem(STORAGE_KEY, next);
  }

  return (
    <ThemeContext.Provider value={{ theme, setTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useAppTheme() {
  return useContext(ThemeContext);
}
