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
import { aiNativeTheme as oledTheme } from "./src/theme";

export default function App() {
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
        <Text style={styles.title}>Multi-Bot ADE Mobile</Text>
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
              placeholderTextColor={oledTheme.colors.textMuted}
            />
            <TextInput
              accessibilityLabel="Email del propietario"
              style={styles.input}
              value={email}
              onChangeText={setEmail}
              placeholder="Email owner"
              placeholderTextColor={oledTheme.colors.textMuted}
            />
            <TextInput
              accessibilityLabel="Contraseña"
              style={styles.input}
              value={password}
              onChangeText={setPassword}
              secureTextEntry
              placeholder="Contraseña"
              placeholderTextColor={oledTheme.colors.textMuted}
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
            {agents.map((a) => (
              <View key={a.id} style={styles.card}>
                <Text style={styles.itemTitle}>
                  {a.name} (@{a.slug})
                </Text>
                <Text style={styles.muted}>Estado: {a.observable_status}</Text>
              </View>
            ))}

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
                  placeholderTextColor={oledTheme.colors.textMuted}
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

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: oledTheme.colors.canvas },
  container: { padding: oledTheme.spacing.lg, gap: oledTheme.spacing.md },
  title: {
    fontSize: oledTheme.typography.lg,
    fontWeight: "700",
    color: oledTheme.colors.textPrimary,
  },
  section: {
    fontSize: oledTheme.typography.sm,
    fontWeight: "600",
    color: oledTheme.colors.textMuted,
    marginTop: oledTheme.spacing.sm,
  },
  card: {
    backgroundColor: oledTheme.colors.surface,
    borderColor: oledTheme.colors.borderSubtle,
    borderWidth: 1,
    borderRadius: oledTheme.radius.md,
    padding: oledTheme.spacing.md,
    gap: oledTheme.spacing.sm,
  },
  cardAmber: {
    backgroundColor: oledTheme.colors.warningSurface,
    borderColor: oledTheme.colors.warning,
    borderWidth: 1,
    borderRadius: oledTheme.radius.md,
    padding: oledTheme.spacing.md,
    gap: oledTheme.spacing.sm,
  },
  itemTitle: {
    color: oledTheme.colors.textPrimary,
    fontWeight: "600",
    fontSize: oledTheme.typography.md,
  },
  muted: { color: oledTheme.colors.textMuted, fontSize: oledTheme.typography.xs },
  error: { color: oledTheme.colors.dangerText, fontSize: oledTheme.typography.xs },
  input: {
    minHeight: 44,
    backgroundColor: oledTheme.colors.input,
    borderColor: oledTheme.colors.borderStrong,
    borderWidth: 1,
    borderRadius: oledTheme.radius.sm,
    paddingHorizontal: oledTheme.spacing.md,
    paddingVertical: oledTheme.spacing.sm,
    color: oledTheme.colors.textPrimary,
    fontSize: oledTheme.typography.sm,
  },
  row: { flexDirection: "row", flexWrap: "wrap", gap: oledTheme.spacing.sm },
  chip: {
    minHeight: 44,
    justifyContent: "center",
    backgroundColor: oledTheme.colors.elevated,
    borderColor: oledTheme.colors.borderSubtle,
    borderWidth: 1,
    paddingHorizontal: oledTheme.spacing.md,
    paddingVertical: oledTheme.spacing.sm,
    borderRadius: oledTheme.radius.sm,
  },
  chipActive: {
    backgroundColor: oledTheme.colors.accent,
    borderColor: oledTheme.colors.accent,
  },
  chipText: { color: oledTheme.colors.textPrimary, fontSize: oledTheme.typography.xs },
  chipActiveText: {
    color: oledTheme.colors.accentForeground,
    fontWeight: "700",
    fontSize: oledTheme.typography.xs,
  },
  btnPrimary: {
    minHeight: 44,
    justifyContent: "center",
    backgroundColor: oledTheme.colors.accent,
    paddingHorizontal: oledTheme.spacing.md,
    paddingVertical: oledTheme.spacing.sm,
    borderRadius: oledTheme.radius.sm,
    alignItems: "center",
  },
  btnApprove: {
    flex: 1,
    minHeight: 44,
    justifyContent: "center",
    backgroundColor: oledTheme.colors.success,
    paddingHorizontal: oledTheme.spacing.md,
    paddingVertical: oledTheme.spacing.sm,
    borderRadius: oledTheme.radius.sm,
    alignItems: "center",
  },
  btnReject: {
    flex: 1,
    minHeight: 44,
    justifyContent: "center",
    backgroundColor: oledTheme.colors.danger,
    paddingHorizontal: oledTheme.spacing.md,
    paddingVertical: oledTheme.spacing.sm,
    borderRadius: oledTheme.radius.sm,
    alignItems: "center",
  },
  btnPrimaryText: {
    color: oledTheme.colors.accentForeground,
    fontWeight: "700",
    fontSize: oledTheme.typography.sm,
  },
  pressed: { opacity: 0.8 },
});
