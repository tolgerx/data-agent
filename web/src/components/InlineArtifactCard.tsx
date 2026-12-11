import { useMemo, useState } from "react";
import { ChevronDown, Code2, Download, Layers, Sparkles } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AgentTrace, RetrievalEvidence, SubagentRun } from "../types";
import { formatCellValue, formatColumnLabel, isMonetaryColumn } from "../utils/format";
import { SqlCodeBlock } from "./SqlCodeBlock";

type DrawerId = "audit" | "semantics" | null;

const DIAG_LABELS: Record<string, { label: string; color: string; bg: string }> = {
  ok: { label: "C+_sem 通过", color: "var(--ok)", bg: "var(--ok-soft)" },
  violation: { label: "C+_sem 拦截", color: "var(--danger)", bg: "var(--danger-soft)" },
  undecidable: { label: "UNDECIDABLE 放行", color: "var(--warn)", bg: "var(--warn-soft)" },
};

const SERIES_COLORS = ["#3b6cf6", "#0ea58a"];

interface InlineArtifactCardProps {
  turnId: string;
  trace?: AgentTrace;
  liveRetrieval?: RetrievalEvidence | null;
  liveSubagents?: SubagentRun[];
  defaultExpanded?: boolean;
}

function SemanticsContent({
  retrieval,
  compressionPct,
}: {
  retrieval: RetrievalEvidence;
  compressionPct: number;
}) {
  return (
    <div className="space-y-3">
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

      <div className="grid gap-3 sm:grid-cols-2">
        <div
          className="rounded-xl border p-3.5"
          style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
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
          style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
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
      </div>

      {retrieval.value_hits.length > 0 && (
        <div
          className="rounded-xl border p-3.5"
          style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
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
                  background: "var(--surface)",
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
        style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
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
    </div>
  );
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

  const [selectedSubIdx, setSelectedSubIdx] = useState(0);
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [activeDrawer, setActiveDrawer] = useState<DrawerId>(null);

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

  if (subruns.length === 0 && !retrieval) {
    return null;
  }

  const compressionPct = retrieval
    ? Math.min(
        100,
        Math.round((retrieval.context_chars / Math.max(retrieval.full_context_chars, 1)) * 100)
      )
    : 0;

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

  // Retrieval-only card (e.g. clarification turn without SQL execution)
  if (subruns.length === 0 && retrieval) {
    return (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.22, ease: "easeOut" }}
        className="card-elevated mt-4 overflow-hidden rounded-2xl border"
        style={{
          background: "var(--surface-elevated)",
          borderColor: "var(--border)",
        }}
      >
        <div
          className="flex items-center justify-between px-4 py-2.5"
          style={{
            background: "var(--surface)",
            borderBottom: expanded ? "1px solid var(--border)" : "none",
          }}
        >
          <span className="inline-flex items-center gap-1.5 text-xs font-semibold" style={{ color: "var(--text)" }}>
            <Layers className="h-3.5 w-3.5" style={{ color: "var(--brand)" }} />
            <span>语义依据</span>
          </span>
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
                <SemanticsContent retrieval={retrieval} compressionPct={compressionPct} />
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </motion.div>
    );
  }

  const res = activeSubrun?.result ?? null;
  const isSingleRowKpi = Boolean(res && res.rows.length === 1 && res.columns.length <= 4);
  const showTable = Boolean(res && !isSingleRowKpi);
  const gradPrefix = `${turnId.replace(/[^A-Za-z0-9_-]/g, "")}-${safeSubIdx}`;

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22, ease: "easeOut" }}
      className="card-elevated mt-4 overflow-hidden rounded-2xl border"
      style={{
        background: "var(--surface-elevated)",
        borderColor: "var(--border)",
      }}
    >
      {/* Top Header Strip */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5"
        style={{
          background: "var(--surface)",
          borderBottom: expanded ? "1px solid var(--border)" : "none",
        }}
      >
        <div className="flex flex-wrap items-center gap-2">
          {subruns.length > 1 && (
            <div
              className="inline-flex items-center rounded-xl p-0.5"
              style={{ background: "var(--surface-muted)" }}
            >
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
                    className="relative inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium outline-none transition-colors"
                    style={{
                      color: active ? "var(--text)" : "var(--text-muted)",
                    }}
                  >
                    {active && (
                      <motion.span
                        layoutId={`subquery-pill-${turnId}`}
                        transition={{ type: "spring", stiffness: 460, damping: 34 }}
                        className="absolute inset-0 rounded-lg shadow-2xs"
                        style={{ background: "var(--surface-elevated)" }}
                      />
                    )}
                    <span className="relative z-10 inline-flex items-center gap-1.5">
                      {repaired && (
                        <span
                          className="h-1.5 w-1.5 rounded-full"
                          style={{ background: "var(--ok)" }}
                        />
                      )}
                      <span>查询 {idx + 1}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {anyRepaired ? (
            <span
              className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
              style={{ background: "var(--ok-soft)", color: "var(--ok)" }}
            >
              <Sparkles className="h-3 w-3" />
              <span>C+_sem 自动纠错</span>
            </span>
          ) : (
            activeSubrun?.diagnostic && (
              <span
                className="rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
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

      {/* Card Body + Bottom Drawer */}
      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="overflow-hidden"
          >
            {/* Visual-First Hero Results */}
            {res && (
              <div className="space-y-4 p-4">
                {isSingleRowKpi && (
                  <div
                    className={`grid gap-3 ${
                      res.columns.length === 1
                        ? "grid-cols-1"
                        : res.columns.length === 2
                          ? "sm:grid-cols-2"
                          : "sm:grid-cols-3"
                    }`}
                  >
                    {res.columns.map((col, idx) => {
                      const val = res.rows[0][idx];
                      const lower = col.toLowerCase();
                      const isDiff = lower.includes("diff") || lower.includes("gap") || col.includes("差额");
                      const numVal = typeof val === "number" ? val : null;
                      const valueColor =
                        isDiff && numVal !== null
                          ? numVal < 0
                            ? "var(--danger)"
                            : numVal > 0
                              ? "var(--ok)"
                              : "var(--text)"
                          : "var(--text)";
                      const accentBar =
                        isDiff && numVal !== null
                          ? numVal < 0
                            ? "var(--danger)"
                            : "var(--ok)"
                          : idx === 0
                            ? "var(--accent)"
                            : idx === 1
                              ? "var(--chart-2)"
                              : "var(--brand)";

                      return (
                        <div
                          key={col}
                          className="relative overflow-hidden rounded-xl border px-4 py-3.5"
                          style={{
                            background: "var(--surface)",
                            borderColor: "var(--border)",
                          }}
                        >
                          <div
                            className="absolute inset-x-0 top-0 h-[3px]"
                            style={{ background: accentBar }}
                          />
                          <div
                            className="text-xs font-medium"
                            style={{ color: "var(--text-muted)" }}
                          >
                            {formatColumnLabel(col)}
                          </div>
                          <div
                            className="mt-1.5 text-2xl font-semibold tracking-tight"
                            style={{
                              color: valueColor,
                              fontVariantNumeric: "tabular-nums",
                            }}
                          >
                            {formatCellValue(val, col, true)}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {chartMeta && (
                  <div
                    className="rounded-xl border p-4"
                    style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                  >
                    <div className="h-64 w-full min-w-0">
                      <ResponsiveContainer width="100%" height="100%">
                        {chartMeta.isSeries ? (
                          <AreaChart data={chartMeta.data}>
                            <defs>
                              {chartMeta.numericCols.map((col, idx) => {
                                const stroke = SERIES_COLORS[idx % SERIES_COLORS.length];
                                return (
                                  <linearGradient
                                    key={col.col}
                                    id={`area-${gradPrefix}-${idx}`}
                                    x1="0"
                                    y1="0"
                                    x2="0"
                                    y2="1"
                                  >
                                    <stop offset="0%" stopColor={stroke} stopOpacity={0.28} />
                                    <stop offset="100%" stopColor={stroke} stopOpacity={0.02} />
                                  </linearGradient>
                                );
                              })}
                            </defs>
                            <CartesianGrid vertical={false} strokeDasharray="3 3" stroke="var(--border)" />
                            <XAxis
                              dataKey={chartMeta.labelCol}
                              axisLine={false}
                              tickLine={false}
                              tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                            />
                            <YAxis
                              yAxisId="left"
                              axisLine={false}
                              tickLine={false}
                              tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                            />
                            {chartMeta.needsDualAxis && (
                              <YAxis
                                yAxisId="right"
                                orientation="right"
                                axisLine={false}
                                tickLine={false}
                                tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                              />
                            )}
                            <Tooltip
                              formatter={(value, name) => [
                                formatCellValue(Number(value), String(name), isMonetaryColumn(String(name))),
                                formatColumnLabel(String(name)),
                              ]}
                              contentStyle={{
                                background: "var(--surface-elevated)",
                                borderColor: "var(--border)",
                                borderRadius: "12px",
                                color: "var(--text)",
                                fontSize: "12px",
                                boxShadow: "0 8px 20px var(--shadow-lg)",
                              }}
                            />
                            {chartMeta.numericCols.length > 1 && (
                              <Legend
                                formatter={(value) => formatColumnLabel(String(value))}
                                wrapperStyle={{ fontSize: "12px", paddingTop: "8px" }}
                              />
                            )}
                            {chartMeta.numericCols.map((col, idx) => {
                              const stroke = SERIES_COLORS[idx % SERIES_COLORS.length];
                              return (
                                <Area
                                  key={col.col}
                                  yAxisId={idx === 1 && chartMeta.needsDualAxis ? "right" : "left"}
                                  type="monotone"
                                  dataKey={col.col}
                                  stroke={stroke}
                                  strokeWidth={2.2}
                                  fill={`url(#area-${gradPrefix}-${idx})`}
                                  dot={{ r: 3, fill: stroke }}
                                  activeDot={{ r: 5 }}
                                />
                              );
                            })}
                          </AreaChart>
                        ) : (
                          <BarChart data={chartMeta.data}>
                            <defs>
                              {chartMeta.numericCols.map((col, idx) => {
                                const fill = SERIES_COLORS[idx % SERIES_COLORS.length];
                                return (
                                  <linearGradient
                                    key={col.col}
                                    id={`bar-${gradPrefix}-${idx}`}
                                    x1="0"
                                    y1="0"
                                    x2="0"
                                    y2="1"
                                  >
                                    <stop offset="0%" stopColor={fill} stopOpacity={0.95} />
                                    <stop offset="100%" stopColor={fill} stopOpacity={0.68} />
                                  </linearGradient>
                                );
                              })}
                            </defs>
                            <CartesianGrid vertical={false} strokeDasharray="3 3" stroke="var(--border)" />
                            <XAxis
                              dataKey={chartMeta.labelCol}
                              axisLine={false}
                              tickLine={false}
                              tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                            />
                            <YAxis
                              yAxisId="left"
                              axisLine={false}
                              tickLine={false}
                              tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                            />
                            {chartMeta.needsDualAxis && (
                              <YAxis
                                yAxisId="right"
                                orientation="right"
                                axisLine={false}
                                tickLine={false}
                                tick={{ fontSize: 12, fill: "var(--text-muted)" }}
                              />
                            )}
                            <Tooltip
                              formatter={(value, name) => [
                                formatCellValue(Number(value), String(name), isMonetaryColumn(String(name))),
                                formatColumnLabel(String(name)),
                              ]}
                              contentStyle={{
                                background: "var(--surface-elevated)",
                                borderColor: "var(--border)",
                                borderRadius: "12px",
                                color: "var(--text)",
                                fontSize: "12px",
                                boxShadow: "0 8px 20px var(--shadow-lg)",
                              }}
                            />
                            {chartMeta.numericCols.length > 1 && (
                              <Legend
                                formatter={(value) => formatColumnLabel(String(value))}
                                wrapperStyle={{ fontSize: "12px", paddingTop: "8px" }}
                              />
                            )}
                            {chartMeta.numericCols.map((col, idx) => (
                              <Bar
                                key={col.col}
                                yAxisId={idx === 1 && chartMeta.needsDualAxis ? "right" : "left"}
                                dataKey={col.col}
                                fill={`url(#bar-${gradPrefix}-${idx})`}
                                radius={[8, 8, 2, 2]}
                              />
                            ))}
                          </BarChart>
                        )}
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                {showTable && res && (
                  <div tabIndex={0} role="region" aria-label="查询结果表" className="table-wrapper scroller">
                    <table>
                      <thead>
                        <tr>
                          {res.columns.map((col, ci) => {
                            const isNumericCol = res.rows.some((r) => typeof r[ci] === "number");
                            return (
                              <th
                                key={col}
                                className={`px-3.5 py-2.5 text-xs font-semibold ${
                                  isNumericCol ? "text-right" : "text-left"
                                }`}
                              >
                                {formatColumnLabel(col)}
                              </th>
                            );
                          })}
                        </tr>
                      </thead>
                      <tbody>
                        {res.rows.map((row, ri) => (
                          <tr key={ri}>
                            {row.map((val, ci) => (
                              <td
                                key={ci}
                                className={`border-t px-3.5 py-2 text-[13px] ${
                                  typeof val === "number" ? "text-right" : "text-left"
                                }`}
                                style={{ borderColor: "var(--border)" }}
                              >
                                {formatCellValue(val, res.columns[ci], false)}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            {/* Bottom Interactive Audit / Semantics Drawer Bar */}
            <div
              className="flex flex-wrap items-center justify-between gap-2 border-t px-3.5 py-2.5"
              style={{
                background: "var(--surface)",
                borderColor: "var(--border)",
              }}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                {(activeSubrun?.sql || (activeSubrun?.attempts.length ?? 0) > 0) && (
                  <button
                    type="button"
                    aria-expanded={activeDrawer === "audit"}
                    onClick={() => setActiveDrawer((prev) => (prev === "audit" ? null : "audit"))}
                    className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors"
                    style={{
                      background:
                        activeDrawer === "audit"
                          ? "var(--surface-elevated)"
                          : "transparent",
                      borderColor:
                        activeDrawer === "audit"
                          ? "var(--border-strong)"
                          : "var(--border)",
                      color: activeDrawer === "audit" ? "var(--text)" : "var(--text-muted)",
                    }}
                  >
                    <Code2 className="h-3.5 w-3.5" />
                    <span>SQL 与审计</span>
                    {activeSubrun && activeSubrun.attempts.length > 1 && (
                      <span
                        className="rounded-full px-1.5 py-0.2 text-[10px] font-semibold"
                        style={{ background: "var(--ok-soft)", color: "var(--ok)" }}
                      >
                        纠错 {activeSubrun.attempts.length} 轮
                      </span>
                    )}
                  </button>
                )}

                {retrieval && (
                  <button
                    type="button"
                    aria-expanded={activeDrawer === "semantics"}
                    onClick={() =>
                      setActiveDrawer((prev) => (prev === "semantics" ? null : "semantics"))
                    }
                    className="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors"
                    style={{
                      background:
                        activeDrawer === "semantics"
                          ? "var(--surface-elevated)"
                          : "transparent",
                      borderColor:
                        activeDrawer === "semantics"
                          ? "var(--border-strong)"
                          : "var(--border)",
                      color:
                        activeDrawer === "semantics" ? "var(--text)" : "var(--text-muted)",
                    }}
                  >
                    <Layers className="h-3.5 w-3.5" />
                    <span>语义依据</span>
                    <span
                      className="rounded-full px-1.5 py-0.2 text-[10px] font-medium"
                      style={{
                        background: "var(--surface-muted)",
                        color: "var(--text-muted)",
                        fontVariantNumeric: "tabular-nums",
                      }}
                    >
                      {compressionPct}%
                    </span>
                  </button>
                )}
              </div>

              {trace && (
                <button
                  type="button"
                  onClick={downloadTrace}
                  aria-label="下载 Trace"
                  className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-xs font-medium transition-colors hover:bg-[var(--surface-muted)]"
                  style={{ color: "var(--text-muted)" }}
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Trace</span>
                </button>
              )}
            </div>

            {/* Expandable Drawer Content */}
            <AnimatePresence initial={false}>
              {activeDrawer !== null && (
                <motion.div
                  key={activeDrawer}
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: "auto", opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.2, ease: "easeOut" }}
                  className="overflow-hidden border-t"
                  style={{
                    background: "var(--surface)",
                    borderColor: "var(--border)",
                  }}
                >
                  <div className="p-4">
                    {activeDrawer === "audit" && (
                      <div className="space-y-3.5">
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
                                  DIAG_LABELS[activeSubrun.diagnostic.status]?.bg ??
                                  "var(--surface-muted)",
                                color:
                                  DIAG_LABELS[activeSubrun.diagnostic.status]?.color ??
                                  "var(--text)",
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
                                background: "var(--surface-elevated)",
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
                            <div
                              className="text-xs font-semibold"
                              style={{ color: "var(--text-muted)" }}
                            >
                              自动纠错轨迹（{activeSubrun.attempts.length} 轮）
                            </div>
                            {activeSubrun.attempts.map((att) => (
                              <div
                                key={att.round}
                                className="space-y-2 rounded-xl border p-3.5"
                                style={{
                                  background: "var(--surface-elevated)",
                                  borderColor: "var(--border)",
                                }}
                              >
                                <div className="flex items-center gap-2 text-xs font-semibold">
                                  <span>第 {att.round + 1} 轮</span>
                                  <span
                                    className="rounded-full px-2 py-0.5 text-[11px]"
                                    style={{
                                      background: att.error
                                        ? "var(--danger-soft)"
                                        : "var(--ok-soft)",
                                      color: att.error ? "var(--danger)" : "var(--ok)",
                                    }}
                                  >
                                    {att.error ? "拦截 / 重修" : "通过"}
                                  </span>
                                </div>
                                {att.error && (
                                  <div
                                    className="text-xs font-medium"
                                    style={{ color: "var(--danger)" }}
                                  >
                                    {att.error}
                                  </div>
                                )}
                                {att.sql && <SqlCodeBlock sql={att.sql} compact />}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}

                    {activeDrawer === "semantics" && retrieval && (
                      <SemanticsContent retrieval={retrieval} compressionPct={compressionPct} />
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
