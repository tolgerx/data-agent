import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Download, Sparkles } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AgentTrace, RetrievalEvidence, SubagentRun } from "../types";
import { SqlCodeBlock } from "./SqlCodeBlock";

type TabId = "result" | "audit" | "semantics";

const DIAG_LABELS: Record<string, { label: string; color: string; bg: string }> = {
  ok: { label: "C+_sem 通过", color: "var(--ok)", bg: "var(--ok-soft)" },
  violation: { label: "C+_sem 拦截", color: "var(--danger)", bg: "var(--danger-soft)" },
  undecidable: { label: "UNDECIDABLE 放行", color: "var(--warn)", bg: "var(--warn-soft)" },
};

function formatCell(value: string | number | null): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") {
    return Number.isInteger(value)
      ? value.toLocaleString("en-US")
      : value.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  return String(value);
}

interface InlineArtifactCardProps {
  turnId: string;
  trace?: AgentTrace;
  liveRetrieval?: RetrievalEvidence | null;
  liveSubagents?: SubagentRun[];
  defaultExpanded?: boolean;
}

export function InlineArtifactCard({
  turnId,
  trace,
  liveRetrieval = null,
  liveSubagents = [],
  defaultExpanded = true,
}: InlineArtifactCardProps) {
  const retrieval = trace?.semantic_evidence ?? liveRetrieval;
  const subruns = trace?.subagent_runs ?? liveSubagents;

  const hasResult = subruns.some((s) => Boolean(s.result));
  const hasAudit = subruns.some((s) => Boolean(s.sql) || s.attempts.length > 0);
  const hasSemantics = Boolean(retrieval);

  const availableTabs = useMemo(() => {
    const list: { id: TabId; label: string }[] = [];
    if (hasResult) list.push({ id: "result", label: "结果" });
    if (hasAudit) list.push({ id: "audit", label: "SQL 与审计" });
    if (hasSemantics) list.push({ id: "semantics", label: "语义依据" });
    return list;
  }, [hasResult, hasAudit, hasSemantics]);

  const [activeTab, setActiveTab] = useState<TabId>(() =>
    hasResult ? "result" : hasAudit ? "audit" : "semantics"
  );
  const [selectedSubIdx, setSelectedSubIdx] = useState(0);
  const [expanded, setExpanded] = useState(defaultExpanded);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  useEffect(() => {
    if (availableTabs.length > 0 && !availableTabs.some((t) => t.id === activeTab)) {
      setActiveTab(availableTabs[0].id);
    }
  }, [availableTabs, activeTab]);

  const safeSubIdx = subruns.length > 0 ? Math.min(selectedSubIdx, subruns.length - 1) : 0;
  const activeSubrun = subruns[safeSubIdx] ?? null;
  const anyRepaired = subruns.some((s) => s.attempts.length > 1);

  const chartMeta = useMemo(() => {
    const res = activeSubrun?.result;
    if (!res || res.rows.length < 2 || res.columns.length < 2) return null;
    const labelCol = res.columns[0];
    const numericCols = res.columns
      .map((col, idx) => ({ col, idx }))
      .filter(
        ({ idx }) => idx > 0 && res.rows.every((r) => typeof r[idx] === "number" || r[idx] === null)
      );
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
    const chosenCols = numericCols.slice(0, 2);
    let needsDualAxis = false;
    if (chosenCols.length === 2) {
      const max0 = Math.max(...data.map((d) => Math.abs(Number(d[chosenCols[0].col]) || 0)), 1);
      const max1 = Math.max(...data.map((d) => Math.abs(Number(d[chosenCols[1].col]) || 0)), 1);
      needsDualAxis = Math.max(max0 / max1, max1 / max0) >= 8;
    }
    return { labelCol, numericCols: chosenCols, data, isSeries, needsDualAxis };
  }, [activeSubrun]);

  if (availableTabs.length === 0) {
    return null;
  }

  const handleTabKeyDown = (idx: number, key: string) => {
    if (key !== "ArrowLeft" && key !== "ArrowRight") return;
    const nextIdx =
      key === "ArrowRight"
        ? (idx + 1) % availableTabs.length
        : (idx - 1 + availableTabs.length) % availableTabs.length;
    setActiveTab(availableTabs[nextIdx].id);
    tabRefs.current[nextIdx]?.focus();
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

  const compressionPct = retrieval
    ? Math.min(
        100,
        Math.round((retrieval.context_chars / Math.max(retrieval.full_context_chars, 1)) * 100)
      )
    : 0;

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22, ease: "easeOut" }}
      className="mt-4 overflow-hidden rounded-2xl border shadow-xs"
      style={{
        background: "var(--surface-elevated)",
        borderColor: "var(--border)",
      }}
    >
      <div
        className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5"
        style={{
          background: "var(--surface)",
          borderBottom: expanded ? "1px solid var(--border)" : "none",
        }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <div
            role="tablist"
            aria-label="分析结果卡片视图"
            className="inline-flex items-center rounded-xl p-0.5"
            style={{ background: "var(--surface-muted)" }}
          >
            {availableTabs.map((tab, idx) => {
              const selected = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[idx] = el;
                  }}
                  role="tab"
                  type="button"
                  aria-selected={selected}
                  onClick={() => {
                    setActiveTab(tab.id);
                    if (!expanded) setExpanded(true);
                  }}
                  onKeyDown={(e) => handleTabKeyDown(idx, e.key)}
                  className="relative rounded-lg px-3 py-1 text-xs font-medium outline-none transition-colors"
                  style={{
                    color: selected ? "var(--text)" : "var(--text-muted)",
                  }}
                >
                  {selected && (
                    <motion.span
                      layoutId={`artifact-tab-${turnId}`}
                      transition={{ type: "spring", stiffness: 460, damping: 34 }}
                      className="absolute inset-0 rounded-lg shadow-xs"
                      style={{ background: "var(--surface-elevated)" }}
                    />
                  )}
                  <span className="relative z-10">{tab.label}</span>
                </button>
              );
            })}
          </div>

          {anyRepaired ? (
            <span
              className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-medium"
              style={{ background: "var(--ok-soft)", color: "var(--ok)" }}
            >
              <Sparkles className="h-3 w-3" />
              <span>C+_sem 自动纠错</span>
            </span>
          ) : (
            activeSubrun?.diagnostic && (
              <span
                className="rounded-full px-2.5 py-0.5 text-[11px] font-medium"
                style={{
                  background: DIAG_LABELS[activeSubrun.diagnostic.status]?.bg ?? "var(--surface-muted)",
                  color: DIAG_LABELS[activeSubrun.diagnostic.status]?.color ?? "var(--text)",
                }}
              >
                {DIAG_LABELS[activeSubrun.diagnostic.status]?.label ?? activeSubrun.diagnostic.status}
              </span>
            )
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {subruns.length > 1 && (
            <div className="flex items-center gap-1">
              {subruns.map((sub, idx) => {
                const active = idx === safeSubIdx;
                const repaired = sub.attempts.length > 1;
                return (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => {
                      setSelectedSubIdx(idx);
                      if (!expanded) setExpanded(true);
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors"
                    style={{
                      background: active ? "var(--accent-soft)" : "var(--surface-elevated)",
                      borderColor: active ? "var(--accent)" : "var(--border)",
                      color: active ? "var(--accent)" : "var(--text-muted)",
                    }}
                  >
                    {repaired && (
                      <span
                        className="h-1.5 w-1.5 rounded-full"
                        style={{ background: "var(--ok)" }}
                      />
                    )}
                    <span>查询 {idx + 1}</span>
                  </button>
                );
              })}
            </div>
          )}

          {trace && (
            <button
              type="button"
              onClick={downloadTrace}
              aria-label="下载 Trace"
              className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-[11px] font-medium transition-opacity hover:opacity-80"
              style={{ color: "var(--text-muted)" }}
            >
              <Download className="h-3.5 w-3.5" />
              <span>Trace</span>
            </button>
          )}

          <button
            type="button"
            aria-expanded={expanded}
            aria-label={expanded ? "收起卡片" : "展开卡片"}
            onClick={() => setExpanded((prev) => !prev)}
            className="inline-flex h-7 w-7 items-center justify-center rounded-lg transition-opacity hover:opacity-80"
            style={{ color: "var(--text-muted)" }}
          >
            <ChevronDown
              className="h-4 w-4 transition-transform duration-150"
              style={{ transform: expanded ? "rotate(0deg)" : "rotate(-90deg)" }}
            />
          </button>
        </div>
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
            <div className="p-4">
              <AnimatePresence mode="wait" initial={false}>
                {activeTab === "result" && activeSubrun?.result && (
                  <motion.div
                    key={`result-${safeSubIdx}`}
                    role="tabpanel"
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={{ duration: 0.14 }}
                    className="space-y-4"
                  >
                    {activeSubrun.result.rows.length === 1 && (
                      <div className="grid gap-3 sm:grid-cols-3">
                        {activeSubrun.result.columns.map((col, idx) => (
                          <div
                            key={col}
                            className="rounded-xl border px-4 py-3.5"
                            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                          >
                            <div className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                              {col}
                            </div>
                            <div
                              className="mt-1 text-xl font-semibold"
                              style={{ fontVariantNumeric: "tabular-nums" }}
                            >
                              {formatCell(activeSubrun.result!.rows[0][idx])}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {chartMeta && (
                      <div
                        className="rounded-xl border p-3.5"
                        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                      >
                        <div className="h-60 w-full min-w-0">
                          <ResponsiveContainer width="100%" height="100%">
                            {chartMeta.isSeries ? (
                              <LineChart data={chartMeta.data}>
                                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                                <XAxis
                                  dataKey={chartMeta.labelCol}
                                  tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                                />
                                <YAxis
                                  yAxisId="left"
                                  tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                                />
                                {chartMeta.needsDualAxis && (
                                  <YAxis
                                    yAxisId="right"
                                    orientation="right"
                                    tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                                  />
                                )}
                                <Tooltip
                                  contentStyle={{
                                    background: "var(--surface-elevated)",
                                    borderColor: "var(--border)",
                                    borderRadius: "10px",
                                    color: "var(--text)",
                                    fontSize: "12px",
                                  }}
                                />
                                {chartMeta.numericCols.length > 1 && (
                                  <Legend wrapperStyle={{ fontSize: "12px", paddingTop: "6px" }} />
                                )}
                                {chartMeta.numericCols.map((col, idx) => (
                                  <Line
                                    key={col.col}
                                    yAxisId={idx === 1 && chartMeta.needsDualAxis ? "right" : "left"}
                                    type="monotone"
                                    dataKey={col.col}
                                    stroke={idx === 0 ? "#2563eb" : "#10b981"}
                                    strokeWidth={2}
                                    dot={{ r: 3 }}
                                  />
                                ))}
                              </LineChart>
                            ) : (
                              <BarChart data={chartMeta.data}>
                                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                                <XAxis
                                  dataKey={chartMeta.labelCol}
                                  tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                                />
                                <YAxis
                                  yAxisId="left"
                                  tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                                />
                                {chartMeta.needsDualAxis && (
                                  <YAxis
                                    yAxisId="right"
                                    orientation="right"
                                    tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                                  />
                                )}
                                <Tooltip
                                  contentStyle={{
                                    background: "var(--surface-elevated)",
                                    borderColor: "var(--border)",
                                    borderRadius: "10px",
                                    color: "var(--text)",
                                    fontSize: "12px",
                                  }}
                                />
                                {chartMeta.numericCols.length > 1 && (
                                  <Legend wrapperStyle={{ fontSize: "12px", paddingTop: "6px" }} />
                                )}
                                {chartMeta.numericCols.map((col, idx) => (
                                  <Bar
                                    key={col.col}
                                    yAxisId={idx === 1 && chartMeta.needsDualAxis ? "right" : "left"}
                                    dataKey={col.col}
                                    fill={idx === 0 ? "#2563eb" : "#10b981"}
                                    radius={[6, 6, 0, 0]}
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
                            {activeSubrun.result.columns.map((col, ci) => {
                              const isNumericCol = activeSubrun.result!.rows.some(
                                (r) => typeof r[ci] === "number"
                              );
                              return (
                                <th
                                  key={col}
                                  className={`px-3.5 py-2.5 text-xs font-semibold ${
                                    isNumericCol ? "text-right" : "text-left"
                                  }`}
                                >
                                  {col}
                                </th>
                              );
                            })}
                          </tr>
                        </thead>
                        <tbody>
                          {activeSubrun.result.rows.map((row, ri) => (
                            <tr key={ri}>
                              {row.map((val, ci) => (
                                <td
                                  key={ci}
                                  className={`border-t px-3.5 py-2 text-[13px] ${
                                    typeof val === "number" ? "text-right" : "text-left"
                                  }`}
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
                  </motion.div>
                )}

                {activeTab === "audit" && (
                  <motion.div
                    key={`audit-${safeSubIdx}`}
                    role="tabpanel"
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={{ duration: 0.14 }}
                    className="space-y-4"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className="rounded-full px-2.5 py-0.5 font-mono text-[11px] font-semibold"
                        style={{ background: "var(--ok-soft)", color: "var(--ok)" }}
                      >
                        只读沙箱
                      </span>
                      {activeSubrun?.diagnostic && (
                        <span
                          className="rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
                          style={{
                            background:
                              DIAG_LABELS[activeSubrun.diagnostic.status]?.bg ?? "var(--surface-muted)",
                            color:
                              DIAG_LABELS[activeSubrun.diagnostic.status]?.color ?? "var(--text)",
                          }}
                        >
                          {DIAG_LABELS[activeSubrun.diagnostic.status]?.label ??
                            activeSubrun.diagnostic.status}
                        </span>
                      )}
                      {trace && (
                        <span
                          className="rounded-full border px-2.5 py-0.5 text-[11px] font-medium"
                          style={{
                            borderColor: "var(--border)",
                            color: "var(--text-muted)",
                            fontVariantNumeric: "tabular-nums",
                          }}
                        >
                          {trace.total_model_calls} 次调用 · {trace.total_tokens ?? "-"} tokens ·{" "}
                          {trace.elapsed_ms} ms
                        </span>
                      )}
                    </div>

                    {activeSubrun?.sql && <SqlCodeBlock sql={activeSubrun.sql} />}

                    {activeSubrun && activeSubrun.attempts.length > 1 && (
                      <div className="space-y-2.5">
                        <div className="text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                          自动纠错轨迹（{activeSubrun.attempts.length} 轮）
                        </div>
                        {activeSubrun.attempts.map((att) => (
                          <div
                            key={att.round}
                            className="space-y-2 rounded-xl border p-3.5"
                            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                          >
                            <div className="flex items-center gap-2 text-xs font-semibold">
                              <span>第 {att.round + 1} 轮</span>
                              <span
                                className="rounded-full px-2 py-0.5 text-[11px]"
                                style={{
                                  background: att.error ? "var(--danger-soft)" : "var(--ok-soft)",
                                  color: att.error ? "var(--danger)" : "var(--ok)",
                                }}
                              >
                                {att.error ? "拦截 / 重修" : "通过"}
                              </span>
                            </div>
                            {att.error && (
                              <div className="text-xs font-medium" style={{ color: "var(--danger)" }}>
                                {att.error}
                              </div>
                            )}
                            {att.sql && <SqlCodeBlock sql={att.sql} compact />}
                          </div>
                        ))}
                      </div>
                    )}
                  </motion.div>
                )}

                {activeTab === "semantics" && retrieval && (
                  <motion.div
                    key="semantics"
                    role="tabpanel"
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -4 }}
                    transition={{ duration: 0.14 }}
                    className="space-y-3.5"
                  >
                    {retrieval.ambiguity_hints.length > 0 && (
                      <div
                        className="rounded-xl border px-3.5 py-2.5 text-xs font-medium"
                        style={{
                          background: "var(--warn-soft)",
                          borderColor: "var(--warn)",
                          color: "var(--warn)",
                        }}
                      >
                        {retrieval.ambiguity_hints[0]}
                      </div>
                    )}

                    <div
                      className="rounded-xl border p-3.5"
                      style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                    >
                      <div className="mb-2 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                        命中指标
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {retrieval.matched_metrics.map((m) => (
                          <span
                            key={m.name}
                            className="rounded-lg px-2.5 py-1 text-xs font-medium"
                            style={{ background: "var(--accent-soft)", color: "var(--accent)" }}
                          >
                            {m.name}
                          </span>
                        ))}
                      </div>
                    </div>

                    <div
                      className="rounded-xl border p-3.5"
                      style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                    >
                      <div className="mb-2 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                        关联表与桥接闭包
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {retrieval.selected_tables.map((t) => {
                          const isBridge = retrieval.bridge_tables.includes(t);
                          return (
                            <span
                              key={t}
                              className="rounded-lg border px-2.5 py-1 font-mono text-xs font-medium"
                              style={{
                                background: isBridge ? "var(--warn-soft)" : "var(--surface-elevated)",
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
                      <div
                        className="rounded-xl border p-3.5"
                        style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                      >
                        <div className="mb-2 text-xs font-semibold" style={{ color: "var(--text-muted)" }}>
                          字段值域对齐
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {retrieval.value_hits.map((h, i) => (
                            <span
                              key={i}
                              className="rounded-lg border px-2.5 py-1 text-xs font-medium"
                              style={{
                                background: "var(--surface-elevated)",
                                borderColor: "var(--border)",
                              }}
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

                    <div
                      className="rounded-xl border p-3.5"
                      style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                    >
                      <div className="mb-2 flex items-center justify-between text-xs font-semibold">
                        <span style={{ color: "var(--text-muted)" }}>上下文裁剪率</span>
                        <span style={{ fontVariantNumeric: "tabular-nums" }}>{compressionPct}%</span>
                      </div>
                      <div
                        className="h-2 overflow-hidden rounded-full"
                        style={{ background: "var(--surface-muted)" }}
                      >
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${compressionPct}%` }}
                          transition={{ duration: 0.4, ease: "easeOut" }}
                          className="h-full rounded-full"
                          style={{ background: "var(--accent)" }}
                        />
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
