"use client";

import { createContext, useContext, useEffect, useState } from "react";

export type AppTheme = "ai-native" | "oled";

interface ThemeContextValue {
  theme: AppTheme;
  setTheme: (theme: AppTheme) => void;
  toggleTheme: () => void;
}

const STORAGE_KEY = "ade-ui-theme";

const ThemeContext = createContext<ThemeContextValue>({
  theme: "ai-native",
  setTheme: () => {},
  toggleTheme: () => {},
});

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = useState<AppTheme>("ai-native");

  useEffect(() => {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    const initial: AppTheme = saved === "oled" ? "oled" : "ai-native";
    setThemeState(initial);
    document.documentElement.dataset.theme = initial;
  }, []);

  function setTheme(next: AppTheme) {
    setThemeState(next);
    document.documentElement.dataset.theme = next;
    window.localStorage.setItem(STORAGE_KEY, next);
  }

  function toggleTheme() {
    setTheme(theme === "ai-native" ? "oled" : "ai-native");
  }

  return (
    <ThemeContext.Provider value={{ theme, setTheme, toggleTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useAppTheme() {
  return useContext(ThemeContext);
}
