import { useCallback, useEffect, useState } from "react";
import { MotionConfig } from "motion/react";
import { ChatThread } from "./components/ChatThread";
import { Header } from "./components/Header";
import { ReplayDialog } from "./components/ReplayDialog";
import { Sidebar } from "./components/Sidebar";
import type {
  AgentStepRecord,
  AgentTrace,
  ChatTurn,
  HealthResponse,
  ModelInfo,
  ReplayCaseMeta,
  RetrievalEvidence,
  SessionDetail,
  SessionSummary,
  SubagentRun,
} from "./types";

function getSystemScheme(): "light" | "dark" {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function getEffectiveScheme(): "light" | "dark" {
  try {
    const stored = localStorage.getItem("color-scheme");
    if (stored === "light" || stored === "dark") return stored;
  } catch {}
  return "light";
}

function makeTitleFromQuestion(text: string): string {
  const clean = text.trim().replace(/\s+/g, " ");
  return clean.length > 32 ? `${clean.slice(0, 32)}…` : clean || "新对话";
}

export default function App() {
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [selectedModel, setSelectedModel] = useState("deepseek-flash");
  const [replayCases, setReplayCases] = useState<ReplayCaseMeta[]>([]);
  const [replayOpen, setReplayOpen] = useState(false);

  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 768 : true
  );
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);

  const [theme, setTheme] = useState<"light" | "dark">(() => getEffectiveScheme());

  useEffect(() => {
    const syncStorage = () => setTheme(getEffectiveScheme());
    window.addEventListener("storage", syncStorage);
    return () => window.removeEventListener("storage", syncStorage);
  }, []);

  const toggleTheme = () => {
    const current = getEffectiveScheme();
    const target: "light" | "dark" = current === "dark" ? "light" : "dark";
    const system = getSystemScheme();
    const meta = document.querySelector('meta[name="color-scheme"]');
    try {
      if (target === "light" && system === "light") {
        localStorage.removeItem("color-scheme");
        if (meta) meta.setAttribute("content", "light");
      } else {
        localStorage.setItem("color-scheme", target);
        if (meta) meta.setAttribute("content", target);
      }
    } catch {}
    setTheme(target);
  };

  const refreshSessions = useCallback(async () => {
    try {
      const res = await fetch("/api/sessions");
      if (!res.ok) return;
      const data: { sessions: SessionSummary[] } = await res.json();
      setSessions(data.sessions ?? []);
    } catch {}
  }, []);

  useEffect(() => {
    fetch("/api/health")
      .then((res) => res.json())
      .then((data: HealthResponse) => {
        setModels(data.models);
        setSelectedModel(data.default_model);
      })
      .catch(() => {});

    fetch("/api/replay/cases")
      .then((res) => res.json())
      .then((data: { cases: ReplayCaseMeta[] }) => setReplayCases(data.cases))
      .catch(() => {});

    refreshSessions();
  }, [refreshSessions]);

  const persistSession = useCallback(
    async (sessionId: string, title: string, nextTurns: ChatTurn[], model: string) => {
      try {
        const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title,
            model,
            turns: nextTurns,
            is_replay: false,
          }),
        });
        if (res.ok) {
          await refreshSessions();
        }
      } catch {}
    },
    [refreshSessions]
  );

  const handleNewChat = () => {
    if (isStreaming) return;
    setActiveSessionId(null);
    setTurns([]);
  };

  const handleSelectSession = async (sessionId: string) => {
    if (isStreaming) return;
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
      if (!res.ok) return;
      const detail: SessionDetail = await res.json();
      setActiveSessionId(detail.id);
      setTurns(detail.turns ?? []);
      if (detail.model && models.some((m) => m.id === detail.model && m.available)) {
        setSelectedModel(detail.model);
      }
    } catch {}
  };

  const handleRenameSession = async (sessionId: string, title: string) => {
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title }),
      });
      if (res.ok) {
        await refreshSessions();
      }
    } catch {}
  };

  const handleDeleteSession = async (sessionId: string) => {
    if (isStreaming) return;
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
      });
      if (res.ok) {
        if (activeSessionId === sessionId) {
          setActiveSessionId(null);
          setTurns([]);
        }
        await refreshSessions();
      }
    } catch {}
  };

  const handleSelectReplay = async (caseId: string) => {
    if (isStreaming) return;
    const res = await fetch(`/api/replay/cases/${encodeURIComponent(caseId)}`);
    if (!res.ok) return;
    const trace: AgentTrace = await res.json();
    const userTurn: ChatTurn = {
      id: `replay-u-${caseId}-${Date.now()}`,
      role: "user",
      content: trace.question,
      steps: [],
    };
    const assistantTurn: ChatTurn = {
      id: `replay-a-${caseId}-${Date.now()}`,
      role: "assistant",
      content: trace.message,
      status: trace.status,
      isReplay: true,
      steps: trace.steps ?? [],
      trace,
    };
    setActiveSessionId(null);
    setTurns([userTurn, assistantTurn]);
  };

  const handleSend = async (text: string) => {
    if (isStreaming) return;

    const existingSession = sessions.find((s) => s.id === activeSessionId);
    const isNewSession = !existingSession;
    const hadPriorSuccess = turns.some((t) => t.role === "assistant" && t.status === "success");
    const isUserLockedTitle = existingSession?.title_source === "user";
    const targetSessionId = activeSessionId ?? `sess_${Date.now()}`;
    const targetTitle = existingSession
      ? existingSession.title
      : makeTitleFromQuestion(turns.find((t) => t.role === "user")?.content ?? text);

    const history = turns
      .filter((t) => t.content.trim())
      .map((t) => {
        if (t.role === "assistant" && (t.trace?.subagent_runs?.length ?? 0) > 0) {
          const trace = t.trace!;
          const subQuestions = trace.subagent_runs.map((r) => r.sub_question).slice(-2);
          const metrics = (trace.semantic_evidence?.matched_metrics ?? [])
            .map((m) => m.name)
            .slice(0, 3);
          const values = (trace.semantic_evidence?.value_hits ?? [])
            .map((v) => v.alias || v.canonical_value)
            .filter(Boolean)
            .slice(0, 4);
          return {
            role: t.role,
            content: t.content,
            query_context: {
              sub_questions: subQuestions,
              metrics,
              values,
            },
          };
        }
        return { role: t.role, content: t.content };
      });

    const userTurn: ChatTurn = {
      id: `u-${Date.now()}`,
      role: "user",
      content: text,
      steps: [],
    };
    const assistantId = `a-${Date.now()}`;
    let latestAssistant: ChatTurn = {
      id: assistantId,
      role: "assistant",
      content: "",
      status: "streaming",
      steps: [],
      liveRetrieval: null,
      liveSubagents: [],
    };

    const baseTurns = [...turns, userTurn];
    setActiveSessionId(targetSessionId);
    setTurns([...baseTurns, latestAssistant]);
    setIsStreaming(true);

    try {
      const response = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text,
          model: selectedModel,
          history,
        }),
      });

      if (!response.ok || !response.body) {
        let detail = "请求失败";
        try {
          const err = await response.json();
          detail = err.detail ?? detail;
        } catch {}
        latestAssistant = { ...latestAssistant, status: "failed", content: detail };
        setTurns([...baseTurns, latestAssistant]);
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n\n");
        buffer = parts.pop() ?? "";

        for (const chunk of parts) {
          const line = chunk
            .split("\n")
            .find((item) => item.startsWith("data: "));
          if (!line) continue;
          const event = JSON.parse(line.slice(6));

          if (event.type === "retrieval") {
            const ev: RetrievalEvidence = event.evidence;
            const inherited: string[] = Array.isArray(event.inherited_context)
              ? event.inherited_context
              : [];
            latestAssistant = {
              ...latestAssistant,
              liveRetrieval: ev,
              inheritedContext: inherited,
            };
            setTurns([...baseTurns, latestAssistant]);
          } else if (event.type === "step") {
            const stepItem: AgentStepRecord = {
              step: event.step,
              action: event.action,
              decision: event.decision,
            };
            latestAssistant = {
              ...latestAssistant,
              steps: [...latestAssistant.steps, stepItem],
            };
            setTurns([...baseTurns, latestAssistant]);
          } else if (event.type === "subagent") {
            const subRun: SubagentRun = event.subagent_run;
            latestAssistant = {
              ...latestAssistant,
              liveSubagents: [...(latestAssistant.liveSubagents ?? []), subRun],
            };
            setTurns([...baseTurns, latestAssistant]);
          } else if (event.type === "done") {
            const trace: AgentTrace = event.trace;
            latestAssistant = {
              ...latestAssistant,
              content: trace.message,
              status: trace.status,
              steps: trace.steps,
              trace,
            };
            setTurns([...baseTurns, latestAssistant]);
          } else if (event.type === "error") {
            latestAssistant = {
              ...latestAssistant,
              status: "failed",
              content: event.message ?? "请求失败",
            };
            setTurns([...baseTurns, latestAssistant]);
          }
        }
      }
    } catch {
      latestAssistant = {
        ...latestAssistant,
        status: "failed",
        content: "网络或服务连接异常",
      };
      setTurns([...baseTurns, latestAssistant]);
    } finally {
      setIsStreaming(false);
      await persistSession(targetSessionId, targetTitle, [...baseTurns, latestAssistant], selectedModel);
      const shouldGenerateTitle =
        !isUserLockedTitle &&
        text.trim() &&
        (isNewSession ||
          existingSession?.title_source === "auto" ||
          (!hadPriorSuccess && latestAssistant.status === "success"));
      if (shouldGenerateTitle) {
        fetch(`/api/sessions/${encodeURIComponent(targetSessionId)}/title`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            question: text,
            answer: latestAssistant.content,
            model: selectedModel,
          }),
        })
          .then((res) => {
            if (res.ok) return refreshSessions();
          })
          .catch(() => {});
      }
    }
  };

  const activeSession = sessions.find((s) => s.id === activeSessionId);
  const isReplayView = turns.some((t) => t.isReplay);
  const activeTitle = activeSession?.title ?? (turns[0]?.content ? makeTitleFromQuestion(turns[0].content) : null);

  return (
    <MotionConfig reducedMotion="user">
      <div className="flex h-screen overflow-hidden" style={{ background: "var(--bg)" }}>
        <Sidebar
          open={sidebarOpen}
          onCollapse={() => setSidebarOpen(false)}
          sessions={sessions}
          activeSessionId={activeSessionId}
          onSelectSession={handleSelectSession}
          onNewChat={handleNewChat}
          onRenameSession={handleRenameSession}
          onDeleteSession={handleDeleteSession}
          onOpenReplay={() => setReplayOpen(true)}
          replayCount={replayCases.filter((c) => c.has_trace).length}
          theme={theme}
          onToggleTheme={toggleTheme}
          disabled={isStreaming}
        />

        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <Header
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            onNewChat={handleNewChat}
            onOpenReplay={() => setReplayOpen(true)}
            replayCount={replayCases.filter((c) => c.has_trace).length}
            activeTitle={activeTitle}
            isReplayView={isReplayView}
          />

          <ChatThread
            turns={turns}
            isStreaming={isStreaming}
            onSend={handleSend}
            models={models}
            selectedModel={selectedModel}
            onSelectModel={setSelectedModel}
          />
        </div>

        <ReplayDialog
          open={replayOpen}
          cases={replayCases}
          onClose={() => setReplayOpen(false)}
          onSelectCase={handleSelectReplay}
        />
      </div>
    </MotionConfig>
  );
}
