import React, { useMemo, useState } from "react";
import {
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import {
  AdeMobileClient,
  MobileAgent,
  MobileApproval,
  MobileProject,
  MobileTask,
} from "./src/api";
import { aiNativeTheme, auroraTheme, getMobileAgentColor, MobileTheme } from "./src/theme";

export default function App() {
  const [themeMode, setThemeMode] = useState<"ai-native" | "aurora">("ai-native");
  const theme = themeMode === "aurora" ? auroraTheme : aiNativeTheme;
  const styles = useMemo(() => createStyles(theme), [theme]);

  const [apiUrl, setApiUrl] = useState("http://192.168.1.10:8000");
  const [email, setEmail] = useState("owner@local.ade");
  const [password, setPassword] = useState("");
  const [loggedIn, setLoggedIn] = useState(false);
  const [projects, setProjects] = useState<MobileProject[]>([]);
  const [activeProject, setActiveProject] = useState<MobileProject | null>(null);
  const [agents, setAgents] = useState<MobileAgent[]>([]);
  const [approvals, setApprovals] = useState<MobileApproval[]>([]);
  const [inputs, setInputs] = useState<MobileTask[]>([]);
  const [replyMap, setReplyMap] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);

  const client = useMemo(() => new AdeMobileClient(apiUrl), [apiUrl]);

  async function refreshProject(projectId: string) {
    const [ag, ap, inp] = await Promise.all([
      client.listAgents(projectId),
      client.listPendingApprovals(projectId),
      client.listPendingInputs(projectId),
    ]);
    setAgents(ag);
    setApprovals(ap);
    setInputs(inp);
  }

  async function handleLogin() {
    setError(null);
    try {
      await client.login(email, password);
      const list = await client.listProjects();
      setProjects(list);
      setLoggedIn(true);
      if (list[0]) {
        setActiveProject(list[0]);
        await refreshProject(list[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error de conexión");
    }
  }

  async function handleApproval(appr: MobileApproval, decision: "approved" | "rejected") {
    if (!activeProject) return;
    await client.decideApproval(activeProject.id, appr, decision);
    await refreshProject(activeProject.id);
  }

  async function handleRespond(taskId: string) {
    if (!activeProject || !replyMap[taskId]?.trim()) return;
    await client.respondTask(activeProject.id, taskId, replyMap[taskId].trim());
    setReplyMap((prev) => ({ ...prev, [taskId]: "" }));
    await refreshProject(activeProject.id);
  }

  return (
    <SafeAreaView style={styles.root}>
      <ScrollView contentContainerStyle={styles.container}>
        <View style={styles.headerRow}>
          <Text style={styles.title}>Multi-Bot ADE Mobile</Text>
          <Pressable
            accessibilityRole="button"
            style={({ pressed }) => [styles.chip, pressed && styles.pressed]}
            onPress={() => setThemeMode((m) => (m === "ai-native" ? "aurora" : "ai-native"))}
          >
            <Text style={styles.chipText}>
              {themeMode === "aurora" ? "AI-Native" : "Aurora UI"}
            </Text>
          </Pressable>
        </View>

        {error ? (
          <Text accessibilityRole="alert" style={styles.error}>
            {error}
          </Text>
        ) : null}

        {!loggedIn ? (
          <View style={styles.card}>
            <TextInput
              accessibilityLabel="URL de la API"
              style={styles.input}
              value={apiUrl}
              onChangeText={setApiUrl}
              placeholder="URL de tu API (ej: https://ade.tudominio.com)"
              placeholderTextColor={theme.colors.textMuted}
            />
            <TextInput
              accessibilityLabel="Email del propietario"
              style={styles.input}
              value={email}
              onChangeText={setEmail}
              placeholder="Email owner"
              placeholderTextColor={theme.colors.textMuted}
            />
            <TextInput
              accessibilityLabel="Contraseña"
              style={styles.input}
              value={password}
              onChangeText={setPassword}
              secureTextEntry
              placeholder="Contraseña"
              placeholderTextColor={theme.colors.textMuted}
            />
            <Pressable
              accessibilityRole="button"
              style={({ pressed }) => [styles.btnPrimary, pressed && styles.pressed]}
              onPress={() => void handleLogin()}
            >
              <Text style={styles.btnPrimaryText}>Conectar</Text>
            </Pressable>
          </View>
        ) : (
          <>
            <View style={styles.row}>
              {projects.map((p) => {
                const isActive = activeProject?.id === p.id;
                return (
                  <Pressable
                    key={p.id}
                    accessibilityRole="button"
                    accessibilityState={{ selected: isActive }}
                    style={({ pressed }) => [
                      styles.chip,
                      isActive ? styles.chipActive : undefined,
                      pressed && styles.pressed,
                    ]}
                    onPress={() => {
                      setActiveProject(p);
                      void refreshProject(p.id);
                    }}
                  >
                    <Text style={isActive ? styles.chipActiveText : styles.chipText}>
                      {p.name}
                    </Text>
                  </Pressable>
                );
              })}
            </View>

            <Text style={styles.section}>Agentes ({agents.length})</Text>
            {agents.map((a) => {
              const agentColor = getMobileAgentColor(a.slug || a.id, themeMode);
              return (
                <View
                  key={a.id}
                  style={[
                    styles.card,
                    { borderLeftWidth: 4, borderLeftColor: agentColor },
                  ]}
                >
                  <Text style={styles.itemTitle}>
                    {a.name}{" "}
                    <Text style={{ color: agentColor }}>(@{a.slug})</Text>
                  </Text>
                  <Text style={styles.muted}>Estado: {a.observable_status}</Text>
                </View>
              );
            })}

            <Text style={styles.section}>Aprobaciones Pendientes ({approvals.length})</Text>
            {approvals.map((ap) => (
              <View key={ap.id} style={styles.cardAmber}>
                <Text style={styles.itemTitle}>
                  {ap.tool_name}.{ap.action_name} ({ap.risk_level})
                </Text>
                <Text style={styles.muted}>{JSON.stringify(ap.redacted_args_json)}</Text>
                <View style={styles.row}>
                  <Pressable
                    accessibilityRole="button"
                    style={({ pressed }) => [styles.btnApprove, pressed && styles.pressed]}
                    onPress={() => void handleApproval(ap, "approved")}
                  >
                    <Text style={styles.btnPrimaryText}>Aprobar</Text>
                  </Pressable>
                  <Pressable
                    accessibilityRole="button"
                    style={({ pressed }) => [styles.btnReject, pressed && styles.pressed]}
                    onPress={() => void handleApproval(ap, "rejected")}
                  >
                    <Text style={styles.btnPrimaryText}>Rechazar</Text>
                  </Pressable>
                </View>
              </View>
            ))}

            <Text style={styles.section}>Inputs Humanos ({inputs.length})</Text>
            {inputs.map((t) => (
              <View key={t.id} style={styles.card}>
                <Text style={styles.itemTitle}>{t.title}</Text>
                <Text style={styles.muted}>{t.question_prompt}</Text>
                <TextInput
                  accessibilityLabel={`Respuesta para ${t.title}`}
                  style={styles.input}
                  value={replyMap[t.id] || ""}
                  onChangeText={(txt) => setReplyMap((prev) => ({ ...prev, [t.id]: txt }))}
                  placeholder="Tu respuesta..."
                  placeholderTextColor={theme.colors.textMuted}
                />
                <Pressable
                  accessibilityRole="button"
                  style={({ pressed }) => [styles.btnPrimary, pressed && styles.pressed]}
                  onPress={() => void handleRespond(t.id)}
                >
                  <Text style={styles.btnPrimaryText}>Enviar y reanudar</Text>
                </Pressable>
              </View>
            ))}
          </>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}

function createStyles(theme: MobileTheme) {
  return StyleSheet.create({
    root: { flex: 1, backgroundColor: theme.colors.canvas },
    container: { padding: theme.spacing.lg, gap: theme.spacing.md },
    headerRow: {
      flexDirection: "row",
      alignItems: "center",
      justifyContent: "space-between",
      gap: theme.spacing.sm,
    },
    title: {
      fontSize: theme.typography.lg,
      fontWeight: "700",
      color: theme.colors.textPrimary,
    },
    section: {
      fontSize: theme.typography.sm,
      fontWeight: "600",
      color: theme.colors.textMuted,
      marginTop: theme.spacing.sm,
    },
    card: {
      backgroundColor: theme.colors.surface,
      borderColor: theme.colors.borderSubtle,
      borderWidth: 1,
      borderRadius: theme.radius.md,
      padding: theme.spacing.md,
      gap: theme.spacing.sm,
    },
    cardAmber: {
      backgroundColor: theme.colors.warningSurface,
      borderColor: theme.colors.warning,
      borderWidth: 1,
      borderRadius: theme.radius.md,
      padding: theme.spacing.md,
      gap: theme.spacing.sm,
    },
    itemTitle: {
      color: theme.colors.textPrimary,
      fontWeight: "600",
      fontSize: theme.typography.md,
    },
    muted: { color: theme.colors.textMuted, fontSize: theme.typography.xs },
    error: { color: theme.colors.dangerText, fontSize: theme.typography.xs },
    input: {
      minHeight: 44,
      backgroundColor: theme.colors.input,
      borderColor: theme.colors.borderStrong,
      borderWidth: 1,
      borderRadius: theme.radius.sm,
      paddingHorizontal: theme.spacing.md,
      paddingVertical: theme.spacing.sm,
      color: theme.colors.textPrimary,
      fontSize: theme.typography.sm,
    },
    row: { flexDirection: "row", flexWrap: "wrap", gap: theme.spacing.sm },
    chip: {
      minHeight: 44,
      justifyContent: "center",
      backgroundColor: theme.colors.elevated,
      borderColor: theme.colors.borderSubtle,
      borderWidth: 1,
      paddingHorizontal: theme.spacing.md,
      paddingVertical: theme.spacing.sm,
      borderRadius: theme.radius.sm,
    },
    chipActive: {
      backgroundColor: theme.colors.accent,
      borderColor: theme.colors.accent,
    },
    chipText: { color: theme.colors.textPrimary, fontSize: theme.typography.xs },
    chipActiveText: {
      color: theme.colors.accentForeground,
      fontWeight: "700",
      fontSize: theme.typography.xs,
    },
    btnPrimary: {
      minHeight: 44,
      justifyContent: "center",
      backgroundColor: theme.colors.accent,
      paddingHorizontal: theme.spacing.md,
      paddingVertical: theme.spacing.sm,
      borderRadius: theme.radius.sm,
      alignItems: "center",
    },
    btnApprove: {
      flex: 1,
      minHeight: 44,
      justifyContent: "center",
      backgroundColor: theme.colors.success,
      paddingHorizontal: theme.spacing.md,
      paddingVertical: theme.spacing.sm,
      borderRadius: theme.radius.sm,
      alignItems: "center",
    },
    btnReject: {
      flex: 1,
      minHeight: 44,
      justifyContent: "center",
      backgroundColor: theme.colors.danger,
      paddingHorizontal: theme.spacing.md,
      paddingVertical: theme.spacing.sm,
      borderRadius: theme.radius.sm,
      alignItems: "center",
    },
    btnPrimaryText: {
      color: theme.colors.accentForeground,
      fontWeight: "700",
      fontSize: theme.typography.sm,
    },
    pressed: { opacity: 0.8 },
  });
}
