import { useEffect, useRef, useState } from "react";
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
  const isStreaming = turn.status === "streaming";
  const [expanded, setExpanded] = useState(() => isStreaming);
  const wasStreamingRef = useRef(isStreaming);

  useEffect(() => {
    if (!wasStreamingRef.current && isStreaming) {
      setExpanded(true);
    } else if (wasStreamingRef.current && !isStreaming) {
      setExpanded(false);
    }
    wasStreamingRef.current = isStreaming;
  }, [isStreaming]);

  const retrieval = turn.trace?.semantic_evidence ?? turn.liveRetrieval ?? null;
  const subruns = turn.trace?.subagent_runs ?? turn.liveSubagents ?? [];
  const repairCount = subruns.filter((s) => s.attempts.length > 1).length;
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

  const compressionPct = retrieval
    ? Math.min(
        100,
        Math.round((retrieval.context_chars / Math.max(retrieval.full_context_chars, 1)) * 100)
      )
    : null;

  return (
    <div className="mb-3">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors hover:bg-[var(--pill-bg)]"
          style={{
            background:
              repairCount > 0 && !isStreaming ? "var(--ok-soft)" : "var(--pill-bg)",
            color:
              repairCount > 0 && !isStreaming ? "var(--ok)" : "var(--text-log)",
          }}
        >
          {isStreaming ? (
            <>
              <span
                className="h-1.5 w-1.5 rounded-full animate-pulse"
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
            className="rounded-md px-2 py-0.5 text-[11px] font-medium"
            style={{ background: "var(--pill-bg)", color: "var(--text-log)" }}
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
              className="ml-2 mt-2.5 space-y-2.5 border-l-[1.5px] pl-4 text-xs"
              style={{
                borderColor: "var(--border)",
                color: "var(--text-log)",
              }}
            >
              {turn.steps.length > 0 && (
                <ul className="space-y-1">
                  {turn.steps.map((st) => {
                    const act = String(st.decision?.action ?? st.action ?? "");
                    return (
                      <li key={st.step} className="flex items-center gap-2">
                        <span className="data-number font-mono text-[11px] opacity-70">
                          {st.step}.
                        </span>
                        <span>{ACTION_LABELS[act] ?? act}</span>
                      </li>
                    );
                  })}
                </ul>
              )}

              {retrieval &&
                (retrieval.matched_metrics.length > 0 || retrieval.selected_tables.length > 0) && (
                  <div className="space-y-1.5">
                    <div>命中指标与关联表</div>
                    <div className="flex flex-wrap gap-1.5">
                      {retrieval.matched_metrics.map((m) => (
                        <span
                          key={m.name}
                          className="rounded-md px-2 py-0.5 text-xs"
                          style={{ background: "var(--pill-bg)", color: "var(--text-log)" }}
                        >
                          {m.name}
                        </span>
                      ))}
                      {retrieval.selected_tables.map((t) => (
                        <span
                          key={t}
                          className="rounded-md px-2 py-0.5 font-mono text-xs"
                          style={{ background: "var(--pill-bg)", color: "var(--text-log)" }}
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

              {retrieval && retrieval.value_hits.length > 0 && (
                <div className="space-y-1.5">
                  <div>字段值域对齐</div>
                  <div className="flex flex-wrap gap-1.5">
                    {retrieval.value_hits.map((h, i) => (
                      <span
                        key={i}
                        className="rounded-md px-2 py-0.5 text-xs"
                        style={{ background: "var(--pill-bg)", color: "var(--text-log)" }}
                      >
                        {h.alias ? `${h.alias} → ` : ""}
                        <code className="font-mono">
                          {h.table}.{h.column}={h.canonical_value}
                        </code>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {compressionPct !== null && (
                <div className="flex items-center gap-2.5">
                  <span className="data-number">上下文裁剪率 {compressionPct}%</span>
                  <div
                    className="h-1 w-20 overflow-hidden rounded-full"
                    style={{ background: "var(--pill-bg)" }}
                  >
                    <div
                      className="h-full rounded-full"
                      style={{ width: `${compressionPct}%`, background: "var(--accent)" }}
                    />
                  </div>
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
