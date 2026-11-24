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
        {error ? <Text style={styles.error}>{error}</Text> : null}

        {!loggedIn ? (
          <View style={styles.card}>
            <TextInput
              style={styles.input}
              value={apiUrl}
              onChangeText={setApiUrl}
              placeholder="URL de tu API (ej: https://ade.tudominio.com)"
              placeholderTextColor="#64748b"
            />
            <TextInput
              style={styles.input}
              value={email}
              onChangeText={setEmail}
              placeholder="Email owner"
              placeholderTextColor="#64748b"
            />
            <TextInput
              style={styles.input}
              value={password}
              onChangeText={setPassword}
              secureTextEntry
              placeholder="Contraseña"
              placeholderTextColor="#64748b"
            />
            <Pressable style={styles.btnPrimary} onPress={() => void handleLogin()}>
              <Text style={styles.btnPrimaryText}>Conectar</Text>
            </Pressable>
          </View>
        ) : (
          <>
            <View style={styles.row}>
              {projects.map((p) => (
                <Pressable
                  key={p.id}
                  style={[
                    styles.chip,
                    activeProject?.id === p.id ? styles.chipActive : undefined,
                  ]}
                  onPress={() => {
                    setActiveProject(p);
                    void refreshProject(p.id);
                  }}
                >
                  <Text style={styles.chipText}>{p.name}</Text>
                </Pressable>
              ))}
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
                    style={styles.btnApprove}
                    onPress={() => void handleApproval(ap, "approved")}
                  >
                    <Text style={styles.btnPrimaryText}>Aprobar</Text>
                  </Pressable>
                  <Pressable
                    style={styles.btnReject}
                    onPress={() => void handleApproval(ap, "rejected")}
                  >
                    <Text style={styles.chipText}>Rechazar</Text>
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
                  style={styles.input}
                  value={replyMap[t.id] || ""}
                  onChangeText={(txt) => setReplyMap((prev) => ({ ...prev, [t.id]: txt }))}
                  placeholder="Tu respuesta..."
                  placeholderTextColor="#64748b"
                />
                <Pressable style={styles.btnPrimary} onPress={() => void handleRespond(t.id)}>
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
  root: { flex: 1, backgroundColor: "#020617" },
  container: { padding: 16, gap: 12 },
  title: { fontSize: 20, fontWeight: "700", color: "#f8fafc" },
  section: { fontSize: 13, fontWeight: "600", color: "#94a3b8", marginTop: 8 },
  card: { backgroundColor: "#0f172a", borderRadius: 12, padding: 12, gap: 8 },
  cardAmber: {
    backgroundColor: "#1c1917",
    borderColor: "#f59e0b",
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
    gap: 8,
  },
  itemTitle: { color: "#e2e8f0", fontWeight: "600", fontSize: 14 },
  muted: { color: "#94a3b8", fontSize: 12 },
  error: { color: "#fda4af", fontSize: 12 },
  input: {
    backgroundColor: "#020617",
    borderColor: "#334155",
    borderWidth: 1,
    borderRadius: 8,
    padding: 10,
    color: "#f8fafc",
  },
  row: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: { backgroundColor: "#1e293b", paddingHorizontal: 10, paddingVertical: 6, borderRadius: 8 },
  chipActive: { backgroundColor: "#0284c7" },
  chipText: { color: "#f8fafc", fontSize: 12 },
  btnPrimary: { backgroundColor: "#38bdf8", padding: 10, borderRadius: 8, alignItems: "center" },
  btnApprove: {
    flex: 1,
    backgroundColor: "#34d399",
    padding: 10,
    borderRadius: 8,
    alignItems: "center",
  },
  btnReject: {
    flex: 1,
    backgroundColor: "#be123c",
    padding: 10,
    borderRadius: 8,
    alignItems: "center",
  },
  btnPrimaryText: { color: "#020617", fontWeight: "700", fontSize: 13 },
});
