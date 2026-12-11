import { useEffect, useState } from "react";
import { ArtifactPane } from "./components/ArtifactPane";
import { ChatPane } from "./components/ChatPane";
import { Header } from "./components/Header";
import { ReplayDialog } from "./components/ReplayDialog";
import type {
  AgentStepRecord,
  AgentTrace,
  ChatTurn,
  HealthResponse,
  ModelInfo,
  ReplayCaseMeta,
  RetrievalEvidence,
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
  return getSystemScheme();
}

export default function App() {
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [selectedModel, setSelectedModel] = useState("deepseek-flash");
  const [replayCases, setReplayCases] = useState<ReplayCaseMeta[]>([]);
  const [replayOpen, setReplayOpen] = useState(false);

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);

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
      if (target === system) {
        localStorage.removeItem("color-scheme");
        if (meta) meta.setAttribute("content", "light dark");
      } else {
        localStorage.setItem("color-scheme", target);
        if (meta) meta.setAttribute("content", target);
      }
    } catch {}
    setTheme(target);
  };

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
  }, []);

  const handleNewChat = () => {
    if (isStreaming) return;
    setTurns([]);
    setActiveTurnId(null);
  };

  const handleSelectReplay = async (caseId: string) => {
    if (isStreaming) return;
    const res = await fetch(`/api/replay/cases/${encodeURIComponent(caseId)}`);
    if (!res.ok) return;
    const trace: AgentTrace = await res.json();
    const userTurn: ChatTurn = {
      id: `replay-u-${caseId}`,
      role: "user",
      content: trace.question,
      steps: [],
    };
    const assistantTurn: ChatTurn = {
      id: `replay-a-${caseId}`,
      role: "assistant",
      content: trace.message,
      status: trace.status,
      isReplay: true,
      steps: trace.steps ?? [],
      trace,
    };
    setTurns([userTurn, assistantTurn]);
    setActiveTurnId(assistantTurn.id);
  };

  const handleSend = async (text: string) => {
    if (isStreaming) return;
    const history = turns
      .filter((t) => t.content.trim())
      .map((t) => ({ role: t.role, content: t.content }));

    const userTurn: ChatTurn = {
      id: `u-${Date.now()}`,
      role: "user",
      content: text,
      steps: [],
    };
    const assistantId = `a-${Date.now()}`;
    const assistantTurn: ChatTurn = {
      id: assistantId,
      role: "assistant",
      content: "",
      status: "streaming",
      steps: [],
      liveRetrieval: null,
      liveSubagents: [],
    };

    setTurns((prev) => [...prev, userTurn, assistantTurn]);
    setActiveTurnId(assistantId);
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
        setTurns((prev) =>
          prev.map((t) => (t.id === assistantId ? { ...t, status: "failed", content: detail } : t))
        );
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
            setTurns((prev) =>
              prev.map((t) => (t.id === assistantId ? { ...t, liveRetrieval: ev } : t))
            );
          } else if (event.type === "step") {
            const stepItem: AgentStepRecord = {
              step: event.step,
              action: event.action,
              decision: event.decision,
            };
            setTurns((prev) =>
              prev.map((t) => (t.id === assistantId ? { ...t, steps: [...t.steps, stepItem] } : t))
            );
          } else if (event.type === "subagent") {
            const subRun: SubagentRun = event.subagent_run;
            setTurns((prev) =>
              prev.map((t) =>
                t.id === assistantId
                  ? { ...t, liveSubagents: [...(t.liveSubagents ?? []), subRun] }
                  : t
              )
            );
          } else if (event.type === "done") {
            const trace: AgentTrace = event.trace;
            setTurns((prev) =>
              prev.map((t) =>
                t.id === assistantId
                  ? {
                      ...t,
                      content: trace.message,
                      status: trace.status,
                      steps: trace.steps,
                      trace,
                    }
                  : t
              )
            );
          } else if (event.type === "error") {
            setTurns((prev) =>
              prev.map((t) =>
                t.id === assistantId
                  ? { ...t, status: "failed", content: event.message ?? "请求失败" }
                  : t
              )
            );
          }
        }
      }
    } catch {
      setTurns((prev) =>
        prev.map((t) => (t.id === assistantId ? { ...t, status: "failed", content: "网络或服务连接异常" } : t))
      );
    } finally {
      setIsStreaming(false);
    }
  };

  const activeTurn = turns.find((t) => t.id === activeTurnId) ?? null;

  return (
    <div className="flex h-screen flex-col overflow-hidden">
      <Header
        models={models}
        selectedModel={selectedModel}
        onSelectModel={setSelectedModel}
        onNewChat={handleNewChat}
        onOpenReplay={() => setReplayOpen(true)}
        replayCount={replayCases.filter((c) => c.has_trace).length}
        theme={theme}
        onToggleTheme={toggleTheme}
      />

      <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[42%_58%]">
        <ChatPane
          turns={turns}
          isStreaming={isStreaming}
          activeTurnId={activeTurnId}
          onSelectTurn={(t) => setActiveTurnId(t.id)}
          onSend={handleSend}
        />
        <ArtifactPane
          trace={activeTurn?.trace ?? null}
          liveRetrieval={activeTurn?.liveRetrieval ?? null}
          liveSubagents={activeTurn?.liveSubagents ?? []}
        />
      </main>

      <ReplayDialog
        open={replayOpen}
        cases={replayCases}
        onClose={() => setReplayOpen(false)}
        onSelectCase={handleSelectReplay}
      />
    </div>
  );
}
