export interface MobileTheme {
  colors: {
    canvas: string;
    surface: string;
    elevated: string;
    input: string;
    borderSubtle: string;
    borderStrong: string;
    textPrimary: string;
    textSecondary: string;
    textMuted: string;
    accent: string;
    accentForeground: string;
    success: string;
    warning: string;
    warningSurface: string;
    danger: string;
    dangerText: string;
  };
  spacing: {
    xs: number;
    sm: number;
    md: number;
    lg: number;
  };
  radius: {
    sm: number;
    md: number;
  };
  typography: {
    xs: number;
    sm: number;
    md: number;
    lg: number;
  };
}

export const aiNativeTheme: MobileTheme = {
  colors: {
    canvas: "#f5f5f7",
    surface: "#ffffff",
    elevated: "#f9fafb",
    input: "#ffffff",
    borderSubtle: "#e2e8f0",
    borderStrong: "#cbd5e1",
    textPrimary: "#0f172a",
    textSecondary: "#334155",
    textMuted: "#475569",
    accent: "#6366f1",
    accentForeground: "#ffffff",
    success: "#10b981",
    warning: "#f59e0b",
    warningSurface: "#fffbeb",
    danger: "#dc2626",
    dangerText: "#b91c1c",
  },
  spacing: { xs: 4, sm: 8, md: 12, lg: 16 },
  radius: { sm: 10, md: 14 },
  typography: { xs: 12, sm: 13, md: 14, lg: 20 },
};

export const auroraTheme: MobileTheme = {
  colors: {
    canvas: "#060914",
    surface: "#0c1020",
    elevated: "#10162a",
    input: "#0d1326",
    borderSubtle: "rgba(255, 255, 255, 0.12)",
    borderStrong: "rgba(255, 255, 255, 0.2)",
    textPrimary: "#f8fafc",
    textSecondary: "#cbd5e1",
    textMuted: "#94a3b8",
    accent: "#0080ff",
    accentForeground: "#ffffff",
    success: "#10b981",
    warning: "#f59e0b",
    warningSurface: "#1c1406",
    danger: "#ef4444",
    dangerText: "#fca5a5",
  },
  spacing: { xs: 4, sm: 8, md: 12, lg: 16 },
  radius: { sm: 10, md: 14 },
  typography: { xs: 12, sm: 13, md: 14, lg: 20 },
};

const MOBILE_AGENT_PALETTE = {
  "ai-native": [
    "#4f46e5",
    "#059669",
    "#7c3aed",
    "#b45309",
    "#be123c",
    "#0e7490",
    "#a21caf",
    "#0f766e",
  ],
  aurora: [
    "#38bdf8",
    "#34d399",
    "#f472b6",
    "#fbbf24",
    "#fb7185",
    "#00ffff",
    "#c084fc",
    "#2dd4bf",
  ],
} as const;

export function getMobileAgentColor(key: string, mode: "ai-native" | "aurora"): string {
  let hash = 0;
  for (let i = 0; i < key.length; i += 1) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  const palette = MOBILE_AGENT_PALETTE[mode];
  return palette[hash % palette.length];
}
