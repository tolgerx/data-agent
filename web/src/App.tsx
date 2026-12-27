import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { BrandMark } from "./components/BrandMark";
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

const REQUEST_TIMEOUT_MS = 8000;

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

async function readErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const data = await res.json();
    if (data && typeof data.detail === "string" && data.detail.trim()) {
      return data.detail.trim();
    }
  } catch {}
  if (res.status === 413) {
    return "请求内容超出大小上限，建议精简内容或新建会话。";
  }
  if (res.status === 429) {
    return "操作或请求过于频繁，请稍后再试。";
  }
  return fallback;
}

export default function App() {
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [selectedModel, setSelectedModel] = useState("deepseek-flash");
  const [replayCases, setReplayCases] = useState<ReplayCaseMeta[]>([]);
  const [replayOpen, setReplayOpen] = useState(false);

  const accessCode = useRef("");
  const activeRevision = useRef(0);
  const activeRun = useRef<{ id: string; controller: AbortController } | null>(null);
  const sessionListRequest = useRef<AbortController | null>(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [authChecked, setAuthChecked] = useState(false);
  const [startupError, setStartupError] = useState(false);
  const [unlocked, setUnlocked] = useState(false);
  const [authInput, setAuthInput] = useState("");
  const [authError, setAuthError] = useState("");
  const [authSubmitting, setAuthSubmitting] = useState(false);

  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth >= 768 : true
  );
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [toast, setToast] = useState<{ id: number; message: string } | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const lastToastRef = useRef<{ message: string; at: number } | null>(null);

  const showToast = useCallback((message: string) => {
    const clean = message.trim();
    if (!clean) return;
    const now = Date.now();
    if (lastToastRef.current?.message === clean && now - lastToastRef.current.at < 8000) {
      return;
    }
    lastToastRef.current = { message: clean, at: now };
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    setToast({ id: now, message: clean });
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null);
      toastTimerRef.current = null;
    }, 5000);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    };
  }, []);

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

  const apiHeaders = useCallback(
    (extra?: Record<string, string>, codeOverride?: string) => {
      const headers: Record<string, string> = { ...extra };
      const code = codeOverride ?? accessCode.current;
      if (code) {
        headers["X-Access-Code"] = code;
      }
      return headers;
    },
    []
  );

  const stopActiveRun = useCallback((reason: "stopped" | "timeout") => {
    const run = activeRun.current;
    if (!run || run.controller.signal.aborted) return;
    void fetch("/api/chat/" + encodeURIComponent(run.id) + "/cancel", {
      method: "POST",
      headers: apiHeaders(),
      keepalive: true,
    }).catch(() => {});
    run.controller.abort(reason);
  }, [apiHeaders]);

  useEffect(() => {
    const onPageHide = () => stopActiveRun("stopped");
    window.addEventListener("pagehide", onPageHide);
    return () => window.removeEventListener("pagehide", onPageHide);
  }, [stopActiveRun]);

  const lockOnUnauthorized = useCallback(() => {
    accessCode.current = "";
    activeRevision.current = 0;
    setActiveSessionId(null);
    setSessions([]);
    setReplayCases([]);
    setTurns([]);
    setUnlocked(false);
    setAuthRequired(true);
    setAuthError("访问口令已失效，请重新输入。");
  }, []);

  const refreshSessions = useCallback(async () => {
    sessionListRequest.current?.abort();
    const controller = new AbortController();
    sessionListRequest.current = controller;
    try {
      const res = await fetch("/api/sessions", {
        headers: apiHeaders(),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]),
      });
      if (controller.signal.aborted) return;
      if (res.status === 401) {
        lockOnUnauthorized();
        return;
      }
      if (!res.ok) {
        if (res.status === 429 || res.status === 503) {
          const detail = await readErrorDetail(res, "请求过于频繁，请稍后再试。");
          if (!controller.signal.aborted) showToast(detail);
        }
        return;
      }
      const data: { sessions: SessionSummary[] } = await res.json();
      if (!controller.signal.aborted) setSessions(data.sessions ?? []);
    } catch {} finally {
      if (sessionListRequest.current === controller) sessionListRequest.current = null;
    }
  }, [apiHeaders, lockOnUnauthorized, showToast]);

  useEffect(() => {
    if (!unlocked) return;
    const controller = new AbortController();
    void refreshSessions();
    void (async () => {
      try {
        const res = await fetch("/api/replay/cases", {
          headers: apiHeaders(),
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]),
        });
        if (controller.signal.aborted) return;
        if (res.status === 401) {
          lockOnUnauthorized();
          return;
        }
        if (res.ok) {
          const data: { cases: ReplayCaseMeta[] } = await res.json();
          if (!controller.signal.aborted) setReplayCases(data.cases);
        }
      } catch {}
    })();
    return () => {
      controller.abort();
      sessionListRequest.current?.abort();
    };
  }, [unlocked, apiHeaders, lockOnUnauthorized, refreshSessions]);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        const res = await fetch("/api/health", {
          headers: { "X-DataAgent-Startup": "1" },
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]),
        });
        if (!res.ok) throw new Error("Health check failed");
        const data: HealthResponse = await res.json();
        if (controller.signal.aborted) return;
        setModels(data.models);
        setSelectedModel(data.default_model);

        try {
          localStorage.removeItem("dataagent-access-code");
          localStorage.removeItem("dataagent-client-id");
        } catch {}
        setAuthRequired(Boolean(data.auth_required));
        setUnlocked(!data.auth_required);
        setAuthChecked(true);
      } catch {
        if (!controller.signal.aborted) {
          setStartupError(true);
          setAuthChecked(true);
        }
      }
    })();
    return () => controller.abort();
  }, []);

  const handleVerifyAccess = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = authInput.trim();
    if (!trimmed || authSubmitting) return;
    setAuthSubmitting(true);
    setAuthError("");
    try {
      const res = await fetch("/api/auth/verify", {
        headers: apiHeaders(undefined, trimmed),
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      });
      if (!res.ok) {
        setAuthError("访问口令不正确。");
        return;
      }
      accessCode.current = trimmed;
      setAuthInput("");
      setUnlocked(true);
    } catch {
      setAuthError("网络连接异常，请重试。");
    } finally {
      setAuthSubmitting(false);
    }
  };

  const handleLogout = () => {
    if (isStreaming) return;
    accessCode.current = "";
    activeRevision.current = 0;
    setUnlocked(false);
    setActiveSessionId(null);
    setTurns([]);
    setSessions([]);
    setReplayCases([]);
    setAuthError("");
  };

  const persistSession = useCallback(
    async (sessionId: string, title: string, nextTurns: ChatTurn[], model: string, revision: number) => {
      try {
        const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
          method: "PUT",
          headers: apiHeaders({ "Content-Type": "application/json" }),
          signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
          body: JSON.stringify({
            title,
            model,
            turns: nextTurns,
            revision,
            is_replay: false,
          }),
        });
        if (res.status === 401) {
          lockOnUnauthorized();
          return;
        }
        if (res.ok) {
          const saved: SessionDetail = await res.json();
          activeRevision.current = saved.revision;
          await refreshSessions();
          return true;
        }
        showToast(await readErrorDetail(res, "会话保存失败，请稍后重试。"));
      } catch {
        showToast("会话保存失败，请检查网络连接。");
      }
      return false;
    },
    [apiHeaders, lockOnUnauthorized, refreshSessions, showToast]
  );

  const handleNewChat = () => {
    if (isStreaming) return;
    activeRevision.current = 0;
    setActiveSessionId(null);
    setTurns([]);
  };

  const handleSelectSession = async (sessionId: string) => {
    if (isStreaming) return;
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
        headers: apiHeaders(),
      });
      if (res.status === 401) {
        lockOnUnauthorized();
        return;
      }
      if (!res.ok) {
        showToast(await readErrorDetail(res, "加载会话失败，请稍后重试。"));
        return;
      }
      const detail: SessionDetail = await res.json();
      activeRevision.current = detail.revision;
      setActiveSessionId(detail.id);
      setTurns(detail.turns ?? []);
      if (detail.model && models.some((m) => m.id === detail.model && m.available)) {
        setSelectedModel(detail.model);
      }
    } catch {
      showToast("加载会话失败，请检查网络连接。");
    }
  };

  const handleRenameSession = async (sessionId: string, title: string) => {
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
        method: "PATCH",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ title }),
      });
      if (res.status === 401) {
        lockOnUnauthorized();
        return;
      }
      if (res.ok) {
        await refreshSessions();
      } else {
        showToast(await readErrorDetail(res, "重命名失败，请稍后重试。"));
      }
    } catch {
      showToast("重命名失败，请检查网络连接。");
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    if (isStreaming) return;
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
        headers: apiHeaders(),
      });
      if (res.status === 401) {
        lockOnUnauthorized();
        return;
      }
      if (res.ok) {
        if (activeSessionId === sessionId) {
          activeRevision.current = 0;
          setActiveSessionId(null);
          setTurns([]);
        }
        await refreshSessions();
      } else {
        showToast(await readErrorDetail(res, "删除会话失败，请稍后重试。"));
      }
    } catch {
      showToast("删除会话失败，请检查网络连接。");
    }
  };

  const handleSelectReplay = async (caseId: string) => {
    if (isStreaming) return;
    try {
      const res = await fetch(`/api/replay/cases/${encodeURIComponent(caseId)}`, {
        headers: apiHeaders(),
      });
      if (res.status === 401) {
        lockOnUnauthorized();
        return;
      }
      if (!res.ok) {
        showToast(await readErrorDetail(res, "加载离线回放失败，请稍后重试。"));
        return;
      }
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
      activeRevision.current = 0;
      setActiveSessionId(null);
      setTurns([userTurn, assistantTurn]);
    } catch {
      showToast("加载离线回放失败，请检查网络连接。");
    }
  };

  const handleSend = async (text: string) => {
    if (activeRun.current || isStreaming) return;
    if (text.trim().length > 2000) {
      showToast("输入问题过长（最多 2000 字符），请精简后重试。");
      return;
    }

    const existingSession = sessions.find((s) => s.id === activeSessionId);
    const isNewSession = !existingSession;
    const hadPriorSuccess = turns.some((t) => t.role === "assistant" && t.status === "success");
    const isUserLockedTitle = existingSession?.title_source === "user";
    const targetSessionId = activeSessionId ?? crypto.randomUUID();
    const revision = activeRevision.current;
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
    const run = { id: crypto.randomUUID(), controller: new AbortController() };
    activeRun.current = run;
    const timer = window.setTimeout(() => stopActiveRun("timeout"), 150_000);
    let shouldPersist = true;
    setActiveSessionId(targetSessionId);
    setTurns([...baseTurns, latestAssistant]);
    setIsStreaming(true);

    try {
      const response = await fetch("/api/chat/stream", {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          message: text,
          model: selectedModel,
          history: history.slice(-20),
          run_id: run.id,
        }),
        signal: run.controller.signal,
      });

      if (response.status === 401) {
        shouldPersist = false;
        lockOnUnauthorized();
        return;
      }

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
              liveRetrieval: null,
              liveSubagents: [],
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
      if (latestAssistant.status === "streaming") {
        latestAssistant = { ...latestAssistant, status: "failed", content: "查询连接提前结束，请重试。" };
        setTurns([...baseTurns, latestAssistant]);
      }
    } catch {
      const reason = run.controller.signal.reason;
      const content = reason === "stopped"
        ? "已停止查询。"
        : reason === "timeout"
          ? "查询已超时，请稍后重试。"
          : "网络或服务连接异常。";
      latestAssistant = { ...latestAssistant, status: "failed", content };
      setTurns([...baseTurns, latestAssistant]);
    } finally {
      window.clearTimeout(timer);
      try {
        if (shouldPersist) {
          const saved = await persistSession(
            targetSessionId, targetTitle, [...baseTurns, latestAssistant], selectedModel, revision,
          );
          const hasAnswer = latestAssistant.status === "success" || latestAssistant.status === "chat";
          if (saved && hasAnswer && !isUserLockedTitle && (isNewSession || !hadPriorSuccess)) {
            void fetch("/api/sessions/" + encodeURIComponent(targetSessionId) + "/title", {
              method: "POST",
              headers: apiHeaders({ "Content-Type": "application/json" }),
              body: "{}",
            }).then((response) => {
              if (response.ok) return refreshSessions();
            }).catch(() => {});
          }
        }
      } finally {
        activeRun.current = null;
        setIsStreaming(false);
      }
    }
  };

  const activeSession = sessions.find((s) => s.id === activeSessionId);
  const isReplayView = turns.some((t) => t.isReplay);
  const activeTitle =
    activeSession?.title ?? (turns[0]?.content ? makeTitleFromQuestion(turns[0].content) : null);

  if (!authChecked) {
    return (
      <div className="flex h-screen items-center justify-center" style={{ background: "var(--bg)" }}>
        <BrandMark size={32} thinking />
      </div>
    );
  }

  if (startupError) {
    return (
      <main className="flex h-screen flex-col items-center justify-center gap-4 bg-[var(--bg)]">
        <p role="alert">服务暂时不可用。</p>
        <button
          type="button"
          className="rounded-lg border border-[var(--border)] px-4 py-2 text-[var(--accent)]"
          onClick={() => window.location.reload()}
        >
          重新连接
        </button>
      </main>
    );
  }

  if (authRequired && !unlocked) {
    return (
      <MotionConfig reducedMotion="user">
        <div
          className="flex h-screen items-center justify-center px-4"
          style={{ background: "var(--bg)", color: "var(--text)" }}
        >
          <form onSubmit={handleVerifyAccess} className="w-full max-w-sm space-y-5">
            <div className="flex flex-col items-center gap-3">
              <BrandMark size={38} />
              <h1 className="text-[22px] font-normal tracking-tight">DataAgent</h1>
            </div>

            <div className="space-y-2.5">
              <input
                type="password"
                value={authInput}
                onChange={(e) => setAuthInput(e.target.value)}
                placeholder="输入访问口令"
                aria-label="输入访问口令"
                autoFocus
                className="composer-input w-full rounded-xl border px-3.5 py-2.5 text-sm outline-none transition-colors focus:border-[var(--border-strong)]"
                style={{
                  background: "var(--surface-elevated)",
                  borderColor: "var(--border)",
                  color: "var(--text)",
                }}
              />
              {authError && (
                <div className="text-xs" style={{ color: "var(--danger)" }}>
                  {authError}
                </div>
              )}
              <button
                type="submit"
                disabled={!authInput.trim() || authSubmitting}
                className="w-full rounded-xl py-2.5 text-sm font-medium transition-opacity disabled:opacity-45"
                style={{
                  background: "var(--btn-submit-bg)",
                  color: "var(--btn-submit-text)",
                }}
              >
                进入工作台
              </button>
            </div>
          </form>
        </div>
      </MotionConfig>
    );
  }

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
          disabled={isStreaming}
          showLogout={authRequired}
          onLogout={handleLogout}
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
            theme={theme}
            onToggleTheme={toggleTheme}
          />

          <ChatThread
            turns={turns}
            isStreaming={isStreaming}
            onSend={handleSend}
          onStop={() => stopActiveRun("stopped")}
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

        <AnimatePresence>
          {toast && (
            <motion.div
              key={toast.id}
              role="status"
              aria-live="polite"
              initial={{ opacity: 0, y: -12 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -12 }}
              transition={{ duration: 0.18 }}
              className="fixed top-4 left-1/2 z-50 flex max-w-[90vw] -translate-x-1/2 items-center gap-2 rounded-[10px] px-3.5 py-2 text-[13px]"
              style={{
                background: "var(--surface-elevated)",
                color: "var(--text)",
                border: "1px solid var(--border)",
                boxShadow: "0 4px 16px var(--shadow-lg)",
              }}
            >
              <AlertCircle size={15} className="shrink-0" style={{ color: "var(--warn)" }} />
              <span className="truncate">{toast.message}</span>
              <button
                type="button"
                aria-label="关闭提示"
                onClick={() => setToast(null)}
                className="ml-1 rounded p-0.5 transition-colors hover:opacity-80"
                style={{ color: "var(--text-muted)" }}
              >
                <X size={14} />
              </button>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </MotionConfig>
  );
}
