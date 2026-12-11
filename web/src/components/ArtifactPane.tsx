import { useMemo, useRef, useState } from "react";
import { Check, Copy, Download } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AgentTrace, RetrievalEvidence, SubagentRun } from "../types";

type TabId = "result" | "semantics" | "audit";

const TABS: { id: TabId; label: string }[] = [
  { id: "result", label: "结果与图表" },
  { id: "semantics", label: "语义依据" },
  { id: "audit", label: "SQL 与审计" },
];

const DIAG_LABELS: Record<string, { label: string; color: string; bg: string }> = {
  ok: { label: "C+_sem 通过", color: "var(--ok)", bg: "var(--ok-soft)" },
  violation: { label: "C+_sem 拦截", color: "var(--danger)", bg: "var(--danger-soft)" },
  undecidable: { label: "UNDECIDABLE 放行", color: "var(--warn)", bg: "var(--warn-soft)" },
};

function formatCell(value: string | number | null): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") {
    return Number.isInteger(value) ? value.toLocaleString("en-US") : value.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  return String(value);
}

interface ArtifactPaneProps {
  trace: AgentTrace | null;
  liveRetrieval: RetrievalEvidence | null;
  liveSubagents: SubagentRun[];
}

export function ArtifactPane({ trace, liveRetrieval, liveSubagents }: ArtifactPaneProps) {
  const [activeTab, setActiveTab] = useState<TabId>("result");
  const [selectedSubIdx, setSelectedSubIdx] = useState(0);
  const [copied, setCopied] = useState(false);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const retrieval = trace?.semantic_evidence ?? liveRetrieval;
  const subruns = trace?.subagent_runs ?? liveSubagents;
  const safeSubIdx = subruns.length > 0 ? Math.min(selectedSubIdx, subruns.length - 1) : 0;
  const activeSubrun = subruns[safeSubIdx] ?? null;

  const chartMeta = useMemo(() => {
    const res = activeSubrun?.result;
    if (!res || res.rows.length < 2 || res.columns.length < 2) return null;
    const labelCol = res.columns[0];
    const numericCols = res.columns
      .map((col, idx) => ({ col, idx }))
      .filter(({ idx }) => idx > 0 && res.rows.every((r) => typeof r[idx] === "number" || r[idx] === null));
    if (numericCols.length === 0) return null;

    const data = res.rows.slice(0, 24).map((row) => {
      const entry: Record<string, string | number> = {
        [labelCol]: String(row[0] ?? ""),
      };
      for (const { col, idx } of numericCols) {
        entry[col] = typeof row[idx] === "number" ? (row[idx] as number) : 0;
      }
      return entry;
    });
    const isSeries = res.rows.length >= 4 && /月|季|month|quarter|date|time|year/i.test(labelCol);
    return { labelCol, numericCols: numericCols.slice(0, 2), data, isSeries };
  }, [activeSubrun]);

  const handleTabKeyDown = (idx: number, key: string) => {
    if (key !== "ArrowLeft" && key !== "ArrowRight") return;
    const nextIdx = key === "ArrowRight" ? (idx + 1) % TABS.length : (idx - 1 + TABS.length) % TABS.length;
    setActiveTab(TABS[nextIdx].id);
    tabRefs.current[nextIdx]?.focus();
  };

  const copySql = async () => {
    if (!activeSubrun?.sql) return;
    await navigator.clipboard.writeText(activeSubrun.sql);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  const downloadTrace = () => {
    if (!trace) return;
    const blob = new Blob([JSON.stringify(trace, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${trace.id ?? "agent-trace"}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="flex h-full min-h-0 flex-col" style={{ background: "var(--bg)" }}>
      <div
        role="tablist"
        aria-label="工作区视图"
        className="flex h-11 shrink-0 items-center justify-between border-b px-4"
        style={{ borderColor: "var(--border)", background: "var(--surface-elevated)" }}
      >
        <div className="flex h-full items-center gap-6">
          {TABS.map((tab, idx) => (
            <button
              key={tab.id}
              ref={(el) => {
                tabRefs.current[idx] = el;
              }}
              id={`tab-${tab.id}`}
              role="tab"
              type="button"
              aria-selected={activeTab === tab.id}
              onClick={() => setActiveTab(tab.id)}
              onKeyDown={(e) => handleTabKeyDown(idx, e.key)}
              className="flex h-full items-center text-sm font-medium outline-none"
              style={{
                color: activeTab === tab.id ? "var(--accent)" : "var(--text-muted)",
              }}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {subruns.length > 1 && (
          <div className="flex items-center gap-1.5">
            {subruns.map((_, idx) => (
              <button
                key={idx}
                type="button"
                onClick={() => setSelectedSubIdx(idx)}
                className="rounded-md border px-2 py-0.5 text-xs font-medium"
                style={{
                  background: idx === safeSubIdx ? "var(--accent-soft)" : "var(--surface)",
                  borderColor: idx === safeSubIdx ? "var(--accent)" : "var(--border)",
                  color: idx === safeSubIdx ? "var(--accent)" : "var(--text-muted)",
                }}
              >
                子查询 {idx + 1}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="scroller flex-1 overflow-y-auto p-5">
        {!trace && !retrieval && subruns.length === 0 ? (
          <div className="flex h-full items-center justify-center">
            <span className="text-sm font-medium" style={{ color: "var(--text-muted)" }}>
              等待查询
            </span>
          </div>
        ) : (
          <>
            {activeTab === "result" && (
              <div role="tabpanel" aria-labelledby="tab-result" tabIndex={0} className="space-y-5 outline-none">
                {!activeSubrun || !activeSubrun.result ? (
                  <div className="rounded-lg border p-5 text-sm font-medium" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
                    {trace?.status === "reject"
                      ? "安全护栏已拒绝请求"
                      : trace?.status === "clarification"
                        ? "等待口径确认"
                        : "暂无可执行结果"}
                  </div>
                ) : (
                  <>
                    {activeSubrun.result.rows.length === 1 && (
                      <div className="grid gap-3 sm:grid-cols-3">
                        {activeSubrun.result.columns.map((col, idx) => (
                          <div
                            key={col}
                            className="rounded-lg border p-4"
                            style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
                          >
                            <div className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                              {col}
                            </div>
                            <div className="mt-1.5 text-xl font-semibold" style={{ fontVariantNumeric: "tabular-nums" }}>
                              {formatCell(activeSubrun.result!.rows[0][idx])}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {chartMeta && (
                      <div
                        className="rounded-lg border p-4"
                        style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
                      >
                        <div className="h-64 w-full">
                          <ResponsiveContainer width="100%" height="100%">
                            {chartMeta.isSeries ? (
                              <LineChart data={chartMeta.data}>
                                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                                <XAxis dataKey={chartMeta.labelCol} tick={{ fontSize: 12, fill: "var(--text-muted)" }} />
                                <YAxis tick={{ fontSize: 12, fill: "var(--text-muted)" }} />
                                <Tooltip />
                                {chartMeta.numericCols.map((col, idx) => (
                                  <Line
                                    key={col.col}
                                    type="monotone"
                                    dataKey={col.col}
                                    stroke={idx === 0 ? "#2563eb" : "#10b981"}
                                    strokeWidth={2}
                                  />
                                ))}
                              </LineChart>
                            ) : (
                              <BarChart data={chartMeta.data}>
                                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                                <XAxis dataKey={chartMeta.labelCol} tick={{ fontSize: 12, fill: "var(--text-muted)" }} />
                                <YAxis tick={{ fontSize: 12, fill: "var(--text-muted)" }} />
                                <Tooltip />
                                {chartMeta.numericCols.map((col, idx) => (
                                  <Bar
                                    key={col.col}
                                    dataKey={col.col}
                                    fill={idx === 0 ? "#2563eb" : "#10b981"}
                                    radius={[4, 4, 0, 0]}
                                  />
                                ))}
                              </BarChart>
                            )}
                          </ResponsiveContainer>
                        </div>
                      </div>
                    )}

                    <div tabIndex={0} role="region" aria-label="查询结果表" className="table-wrapper scroller">
                      <table>
                        <thead>
                          <tr>
                            {activeSubrun.result.columns.map((col) => (
                              <th key={col} className="px-3.5 py-2.5 text-left text-xs font-semibold">
                                {col}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {activeSubrun.result.rows.map((row, ri) => (
                            <tr key={ri} className="border-t" style={{ borderColor: "var(--border)" }}>
                              {row.map((val, ci) => (
                                <td
                                  key={ci}
                                  className={`border-t px-3.5 py-2 text-sm ${typeof val === "number" ? "text-right" : "text-left"}`}
                                  style={{ borderColor: "var(--border)" }}
                                >
                                  {formatCell(val)}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </div>
            )}

            {activeTab === "semantics" && (
              <div role="tabpanel" aria-labelledby="tab-semantics" tabIndex={0} className="space-y-4 outline-none">
                {!retrieval ? (
                  <div className="rounded-lg border p-5 text-sm font-medium" style={{ borderColor: "var(--border)", color: "var(--text-muted)" }}>
                    未触发语义检索
                  </div>
                ) : (
                  <>
                    {retrieval.ambiguity_hints.length > 0 && (
                      <div
                        className="rounded-lg border p-4 text-sm font-medium"
                        style={{ background: "var(--warn-soft)", borderColor: "var(--warn)", color: "var(--warn)" }}
                      >
                        {retrieval.ambiguity_hints[0]}
                      </div>
                    )}

                    <div className="rounded-lg border p-4" style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}>
                      <div className="mb-2.5 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                        命中指标
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {retrieval.matched_metrics.map((m) => (
                          <span
                            key={m.name}
                            className="rounded-md px-2.5 py-1 text-xs font-medium"
                            style={{ background: "var(--accent-soft)", color: "var(--accent)" }}
                          >
                            {m.name}
                          </span>
                        ))}
                      </div>
                    </div>

                    <div className="rounded-lg border p-4" style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}>
                      <div className="mb-2.5 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                        关联表与桥接闭包
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {retrieval.selected_tables.map((t) => {
                          const isBridge = retrieval.bridge_tables.includes(t);
                          return (
                            <span
                              key={t}
                              className="rounded-md border px-2.5 py-1 font-mono text-xs font-medium"
                              style={{
                                background: isBridge ? "var(--warn-soft)" : "var(--surface)",
                                borderColor: "var(--border)",
                                color: isBridge ? "var(--warn)" : "var(--text)",
                              }}
                            >
                              {t}
                            </span>
                          );
                        })}
                      </div>
                    </div>

                    {retrieval.value_hits.length > 0 && (
                      <div className="rounded-lg border p-4" style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}>
                        <div className="mb-2.5 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                          字段值域对齐
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {retrieval.value_hits.map((h, i) => (
                            <span
                              key={i}
                              className="rounded-md border px-2.5 py-1 text-xs font-medium"
                              style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                            >
                              {h.alias ? `${h.alias} → ` : ""}
                              <code className="font-mono">{h.table}.{h.column}={h.canonical_value}</code>
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    <div className="rounded-lg border p-4" style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}>
                      <div className="mb-2 flex items-center justify-between text-xs font-semibold">
                        <span style={{ color: "var(--text-muted)" }}>上下文裁剪率</span>
                        <span style={{ fontVariantNumeric: "tabular-nums" }}>
                          {Math.round((retrieval.context_chars / Math.max(retrieval.full_context_chars, 1)) * 100)}%
                        </span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full" style={{ background: "var(--surface-muted)" }}>
                        <div
                          className="h-full rounded-full"
                          style={{
                            width: `${Math.min(100, Math.round((retrieval.context_chars / Math.max(retrieval.full_context_chars, 1)) * 100))}%`,
                            background: "var(--accent)",
                          }}
                        />
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}

            {activeTab === "audit" && (
              <div role="tabpanel" aria-labelledby="tab-audit" tabIndex={0} className="space-y-4 outline-none">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className="rounded-md px-2.5 py-1 font-mono text-xs font-semibold"
                      style={{ background: "var(--ok-soft)", color: "var(--ok)" }}
                    >
                      只读沙箱
                    </span>
                    {activeSubrun?.diagnostic && (
                      <span
                        className="rounded-md px-2.5 py-1 text-xs font-semibold"
                        style={{
                          background: DIAG_LABELS[activeSubrun.diagnostic.status]?.bg ?? "var(--surface-muted)",
                          color: DIAG_LABELS[activeSubrun.diagnostic.status]?.color ?? "var(--text)",
                        }}
                      >
                        {DIAG_LABELS[activeSubrun.diagnostic.status]?.label ?? activeSubrun.diagnostic.status}
                      </span>
                    )}
                    {trace && (
                      <span
                        className="rounded-md border px-2.5 py-1 text-xs font-medium"
                        style={{ borderColor: "var(--border)", fontVariantNumeric: "tabular-nums" }}
                      >
                        {trace.total_model_calls} 次调用 · {trace.total_tokens ?? "-"} tokens · {trace.elapsed_ms} ms
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {activeSubrun?.sql && (
                      <button
                        type="button"
                        onClick={copySql}
                        className="inline-flex h-7 items-center gap-1 rounded-md border px-2.5 text-xs font-medium"
                        style={{ borderColor: "var(--border)", background: "var(--surface-elevated)" }}
                      >
                        {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                        <span>{copied ? "已复制" : "复制 SQL"}</span>
                      </button>
                    )}
                    {trace && (
                      <button
                        type="button"
                        onClick={downloadTrace}
                        className="inline-flex h-7 items-center gap-1 rounded-md border px-2.5 text-xs font-medium"
                        style={{ borderColor: "var(--border)", background: "var(--surface-elevated)" }}
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>Trace</span>
                      </button>
                    )}
                  </div>
                </div>

                {activeSubrun?.sql && (
                  <pre
                    className="scroller overflow-x-auto rounded-lg border p-4 font-mono text-xs leading-relaxed"
                    style={{
                      background: "var(--surface)",
                      borderColor: "var(--border)",
                      color: "var(--text)",
                    }}
                  >
                    <code>{activeSubrun.sql}</code>
                  </pre>
                )}

                {activeSubrun && activeSubrun.attempts.length > 1 && (
                  <div className="space-y-2.5">
                    <div className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                      自动纠错轨迹（{activeSubrun.attempts.length} 轮）
                    </div>
                    {activeSubrun.attempts.map((att) => (
                      <div
                        key={att.round}
                        className="rounded-lg border p-3.5"
                        style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
                      >
                        <div className="mb-1.5 flex items-center gap-2 text-xs font-semibold">
                          <span>第 {att.round + 1} 轮</span>
                          <span
                            className="rounded px-1.5 py-0.5"
                            style={{
                              background: att.error ? "var(--danger-soft)" : "var(--ok-soft)",
                              color: att.error ? "var(--danger)" : "var(--ok)",
                            }}
                          >
                            {att.error ? "拦截/重修" : "通过"}
                          </span>
                        </div>
                        {att.error && (
                          <div className="mb-2 text-xs font-medium" style={{ color: "var(--danger)" }}>
                            {att.error}
                          </div>
                        )}
                        {att.sql && (
                          <pre className="scroller overflow-x-auto rounded border p-2.5 font-mono text-xs" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
                            <code>{att.sql}</code>
                          </pre>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
