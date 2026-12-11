import { useState } from "react";
import { CheckCircle2, ChevronRight, ShieldCheck } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type { ChatTurn } from "../types";

const ACTION_LABELS: Record<string, string> = {
  lookup_semantics: "检索语义口径",
  inspect_values: "校验字段枚举值",
  run_sql: "生成并执行 SQL",
  clarify: "发起口径澄清",
  reject: "触发安全拒绝",
  answer: "汇总分析结果",
  format_error: "修正输出格式",
};

function getStreamingLabel(turn: ChatTurn): string {
  const lastStep = turn.steps[turn.steps.length - 1];
  const act = String(lastStep?.decision?.action ?? lastStep?.action ?? "");
  if (act === "run_sql") return "正在生成并校验 SQL…";
  if (act === "inspect_values") return "正在校验枚举值…";
  if (act === "answer") return "正在汇总分析结果…";
  if (act === "lookup_semantics" || turn.liveRetrieval) return "正在解析业务口径…";
  return "正在检索语义口径…";
}

function formatDuration(ms?: number): string | null {
  if (!ms || ms <= 0) return null;
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function ThinkingAccordion({ turn }: { turn: ChatTurn }) {
  const [expanded, setExpanded] = useState(false);

  const retrieval = turn.trace?.semantic_evidence ?? turn.liveRetrieval ?? null;
  const subruns = turn.trace?.subagent_runs ?? turn.liveSubagents ?? [];
  const repairCount = subruns.filter((s) => s.attempts.length > 1).length;
  const isStreaming = turn.status === "streaming";
  const durationLabel = formatDuration(turn.trace?.elapsed_ms);

  if (!isStreaming && turn.steps.length === 0 && !retrieval) {
    return null;
  }

  let summaryText = "";
  if (isStreaming) {
    summaryText = getStreamingLabel(turn);
  } else if (repairCount > 0) {
    const parts = [`已自动修正 ${repairCount} 次口径`, `${turn.steps.length} 步`];
    if (durationLabel) parts.push(durationLabel);
    summaryText = parts.join(" · ");
  } else {
    const parts = ["已完成", `${turn.steps.length} 步`];
    if (durationLabel) parts.push(durationLabel);
    summaryText = parts.join(" · ");
  }

  return (
    <div className="mb-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition-opacity hover:opacity-85"
          style={{
            background:
              repairCount > 0 && !isStreaming ? "var(--ok-soft)" : "var(--surface)",
            color:
              repairCount > 0 && !isStreaming ? "var(--ok)" : "var(--text-muted)",
          }}
        >
          {isStreaming ? (
            <>
              <span
                className="h-2 w-2 rounded-full animate-pulse"
                style={{ background: "var(--accent)" }}
              />
              <span className="thinking-shimmer">{summaryText}</span>
            </>
          ) : repairCount > 0 ? (
            <>
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>{summaryText}</span>
            </>
          ) : (
            <>
              <CheckCircle2 className="h-3.5 w-3.5" />
              <span>{summaryText}</span>
            </>
          )}
          <ChevronRight
            className="h-3.5 w-3.5 transition-transform duration-150"
            style={{ transform: expanded ? "rotate(90deg)" : "rotate(0deg)" }}
          />
        </button>

        {turn.isReplay && (
          <span
            className="rounded-full px-2 py-0.5 text-[11px] font-medium"
            style={{ background: "var(--surface-muted)", color: "var(--text-muted)" }}
          >
            回放
          </span>
        )}
      </div>

      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="overflow-hidden"
          >
            <div
              className="mt-2 space-y-2.5 rounded-xl border px-3.5 py-3 text-xs"
              style={{
                background: "var(--surface)",
                borderColor: "var(--border)",
                color: "var(--text-muted)",
              }}
            >
              {turn.steps.length > 0 && (
                <ul className="space-y-1.5">
                  {turn.steps.map((st) => {
                    const act = String(st.decision?.action ?? st.action ?? "");
                    return (
                      <li key={st.step} className="flex items-center gap-2.5">
                        <span className="font-mono text-[11px] opacity-70">#{st.step}</span>
                        <span style={{ color: "var(--text)" }}>{ACTION_LABELS[act] ?? act}</span>
                      </li>
                    );
                  })}
                </ul>
              )}

              {retrieval && (retrieval.matched_metrics.length > 0 || retrieval.selected_tables.length > 0) && (
                <div className="flex flex-wrap gap-1.5 border-t pt-2" style={{ borderColor: "var(--border)" }}>
                  {retrieval.matched_metrics.map((m) => (
                    <span
                      key={m.name}
                      className="rounded-md px-2 py-0.5 text-[11px] font-medium"
                      style={{ background: "var(--accent-soft)", color: "var(--accent)" }}
                    >
                      {m.name}
                    </span>
                  ))}
                  {retrieval.selected_tables.map((t) => (
                    <span
                      key={t}
                      className="rounded-md border px-2 py-0.5 font-mono text-[11px]"
                      style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
                    >
                      {t}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
