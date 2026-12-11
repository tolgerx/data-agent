import { useMemo, useState } from "react";
import { Check, Code2, Download, Layers, ShieldCheck } from "lucide-react";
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

const DIAG_SHORT: Record<string, string> = {
  ok: "C+_sem 通过",
  violation: "C+_sem 拦截",
  undecidable: "UNDECIDABLE 放行",
};

const SERIES_COLORS = ["#20808d", "#4f6bed"];

interface InlineArtifactCardProps {
  turnId: string;
  trace?: AgentTrace;
  liveRetrieval?: RetrievalEvidence | null;
  liveSubagents?: SubagentRun[];
}

function SemanticsTimeline({
  retrieval,
  compressionPct,
}: {
  retrieval: RetrievalEvidence;
  compressionPct: number;
}) {
  return (
    <div
      className="ml-1.5 space-y-2.5 border-l-[1.5px] pl-4 text-xs"
      style={{ borderColor: "var(--border)", color: "var(--text-log)" }}
    >
      {retrieval.ambiguity_hints.length > 0 && (
        <div style={{ color: "var(--warn)" }}>{retrieval.ambiguity_hints[0]}</div>
      )}

      {(retrieval.matched_metrics.length > 0 || retrieval.selected_tables.length > 0) && (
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
            {retrieval.selected_tables.map((t) => {
              const isBridge = retrieval.bridge_tables.includes(t);
              return (
                <span
                  key={t}
                  className="rounded-md px-2 py-0.5 font-mono text-xs"
                  style={{
                    background: isBridge ? "var(--warn-soft)" : "var(--pill-bg)",
                    color: isBridge ? "var(--warn)" : "var(--text-log)",
                  }}
                >
                  {t}
                </span>
              );
            })}
          </div>
        </div>
      )}

      {retrieval.value_hits.length > 0 && (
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

      <div className="flex items-center gap-2.5">
        <span className="data-number">上下文裁剪率 {compressionPct}%</span>
        <div
          className="h-1 w-20 overflow-hidden rounded-full"
          style={{ background: "var(--pill-bg)" }}
        >
          <motion.div
            initial={{ width: 0 }}
            animate={{ width: `${compressionPct}%` }}
            transition={{ duration: 0.35, ease: "easeOut" }}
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
}: InlineArtifactCardProps) {
  const retrieval = trace?.semantic_evidence ?? liveRetrieval;
  const subruns = trace?.subagent_runs ?? liveSubagents;

  const [selectedSubIdx, setSelectedSubIdx] = useState(0);
  const [activeDrawer, setActiveDrawer] = useState<DrawerId>(null);

  const safeSubIdx = subruns.length > 0 ? Math.min(selectedSubIdx, subruns.length - 1) : 0;
  const activeSubrun = subruns[safeSubIdx] ?? null;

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

  if (subruns.length === 0) {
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

  const res = activeSubrun?.result ?? null;
  const isSingleRowKpi = Boolean(res && res.rows.length === 1 && res.columns.length <= 4);
  const showTable = Boolean(res && !isSingleRowKpi);
  const gradPrefix = `${turnId.replace(/[^A-Za-z0-9_-]/g, "")}-${safeSubIdx}`;
  const diagStatus = activeSubrun?.diagnostic?.status;
  const attemptCount = activeSubrun?.attempts.length ?? 0;

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2, ease: "easeOut" }}
      className="mt-4 overflow-hidden rounded-[12px] border"
      style={{
        background: "var(--surface-elevated)",
        borderColor: "var(--border)",
      }}
    >
      {/* Multi-subquery switcher (only when >1 subquery) */}
      {subruns.length > 1 && (
        <div className="flex items-center gap-1.5 px-5 pt-3.5">
          {subruns.map((sub, idx) => {
            const active = idx === safeSubIdx;
            const repaired = sub.attempts.length > 1;
            return (
              <button
                key={idx}
                type="button"
                onClick={() => setSelectedSubIdx(idx)}
                className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium transition-colors"
                style={{
                  background: active ? "var(--pill-bg)" : "transparent",
                  color: active ? "var(--text)" : "var(--text-muted)",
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

      {/* Pure Result Content directly on white card */}
      {res && (
        <div className="space-y-4 px-5 py-4">
          {isSingleRowKpi && (
            <div
              className={
                res.columns.length === 1
                  ? "flex flex-col"
                  : `grid gap-4 ${
                      res.columns.length === 2 ? "sm:grid-cols-2" : "sm:grid-cols-3"
                    } sm:divide-x`
              }
              style={{ borderColor: "var(--border)" }}
            >
              {res.columns.map((col, idx) => {
                const val = res.rows[0][idx];
                const lower = col.toLowerCase();
                const isDiff =
                  lower.includes("diff") || lower.includes("gap") || col.includes("差额");
                const numVal = typeof val === "number" ? val : null;
                const valueColor =
                  isDiff && numVal !== null
                    ? numVal < 0
                      ? "var(--danger)"
                      : numVal > 0
                        ? "var(--ok)"
                        : "var(--text)"
                    : "var(--text)";

                return (
                  <div
                    key={col}
                    className={idx > 0 ? "sm:pl-4" : ""}
                    style={{ borderColor: "var(--border)" }}
                  >
                    <div
                      className="text-[13px] font-normal"
                      style={{ color: "var(--text-muted)" }}
                    >
                      {formatColumnLabel(col)}
                    </div>
                    <div
                      className={`data-number mt-1.5 whitespace-nowrap font-mono font-medium leading-tight tracking-tight ${
                        res.columns.length === 1
                          ? "text-[28px]"
                          : res.columns.length === 2
                            ? "text-[24px]"
                            : "text-[21px]"
                      }`}
                      style={{ color: valueColor }}
                    >
                      {formatCellValue(val, col, true)}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {chartMeta && (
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
                            <stop offset="0%" stopColor={stroke} stopOpacity={0.22} />
                            <stop offset="100%" stopColor={stroke} stopOpacity={0.01} />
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
                        formatCellValue(
                          Number(value),
                          String(name),
                          isMonetaryColumn(String(name))
                        ),
                        formatColumnLabel(String(name)),
                      ]}
                      contentStyle={{
                        background: "var(--surface-elevated)",
                        borderColor: "var(--border)",
                        borderRadius: "10px",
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
                          strokeWidth={2}
                          fill={`url(#area-${gradPrefix}-${idx})`}
                          dot={{ r: 2.5, fill: stroke }}
                          activeDot={{ r: 4.5 }}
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
                            <stop offset="0%" stopColor={fill} stopOpacity={0.92} />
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
                        formatCellValue(
                          Number(value),
                          String(name),
                          isMonetaryColumn(String(name))
                        ),
                        formatColumnLabel(String(name)),
                      ]}
                      contentStyle={{
                        background: "var(--surface-elevated)",
                        borderColor: "var(--border)",
                        borderRadius: "10px",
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
                        radius={[6, 6, 2, 2]}
                      />
                    ))}
                  </BarChart>
                )}
              </ResponsiveContainer>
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
                          className={`px-3.5 py-2.5 text-xs font-medium ${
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

      {/* Minimal Borderless Bottom Toolbar */}
      <div
        className="flex flex-wrap items-center justify-between gap-3 border-t px-5 py-2.5 text-xs"
        style={{
          borderColor: "var(--border)",
          color: "var(--text-muted)",
        }}
      >
        <div className="flex flex-wrap items-center gap-3.5">
          {(activeSubrun?.sql || attemptCount > 0) && (
            <button
              type="button"
              aria-expanded={activeDrawer === "audit"}
              onClick={() => setActiveDrawer((prev) => (prev === "audit" ? null : "audit"))}
              className="inline-flex items-center gap-1.5 font-normal transition-colors hover:text-[var(--text)]"
              style={{
                color: activeDrawer === "audit" ? "var(--text)" : "var(--text-muted)",
              }}
            >
              <Code2 className="h-3.5 w-3.5" />
              <span>SQL 与审计</span>
            </button>
          )}

          {retrieval && (
            <button
              type="button"
              aria-expanded={activeDrawer === "semantics"}
              onClick={() =>
                setActiveDrawer((prev) => (prev === "semantics" ? null : "semantics"))
              }
              className="data-number inline-flex items-center gap-1.5 font-normal transition-colors hover:text-[var(--text)]"
              style={{
                color: activeDrawer === "semantics" ? "var(--text)" : "var(--text-muted)",
              }}
            >
              <Layers className="h-3.5 w-3.5" />
              <span>语义依据 {compressionPct}%</span>
            </button>
          )}

          {(attemptCount > 1 || diagStatus) && (
            <button
              type="button"
              onClick={() => setActiveDrawer((prev) => (prev === "audit" ? null : "audit"))}
              className="inline-flex items-center gap-1 font-normal transition-opacity hover:opacity-80"
              style={{
                color:
                  attemptCount > 1 || diagStatus === "ok"
                    ? "var(--ok)"
                    : diagStatus === "violation"
                      ? "var(--danger)"
                      : "var(--warn)",
              }}
            >
              {attemptCount > 1 ? (
                <>
                  <ShieldCheck className="h-3.5 w-3.5" />
                  <span>自动纠错 {attemptCount} 轮</span>
                </>
              ) : diagStatus === "ok" ? (
                <>
                  <Check className="h-3.5 w-3.5" />
                  <span>校验通过</span>
                </>
              ) : diagStatus === "undecidable" ? (
                <span>UNDECIDABLE</span>
              ) : (
                <span>口径拦截</span>
              )}
            </button>
          )}
        </div>

        {trace && (
          <button
            type="button"
            onClick={downloadTrace}
            aria-label="下载 Trace"
            className="inline-flex items-center gap-1 font-normal transition-colors hover:text-[var(--text)]"
            style={{ color: "var(--text-muted)" }}
          >
            <Download className="h-3.5 w-3.5" />
            <span>Trace</span>
          </button>
        )}
      </div>

      {/* Expandable Progressive Disclosure Drawer */}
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
            <div className="px-5 py-4">
              {activeDrawer === "audit" && (
                <div className="space-y-3.5">
                  <div
                    className="data-number flex flex-wrap items-center gap-2 text-xs"
                    style={{ color: "var(--text-log)" }}
                  >
                    <span>只读沙箱</span>
                    {diagStatus && (
                      <span>· {DIAG_SHORT[diagStatus] ?? diagStatus}</span>
                    )}
                    {trace && (
                      <span>
                        · {trace.total_model_calls} 次调用 · {trace.total_tokens ?? "-"} tokens ·{" "}
                        {trace.elapsed_ms} ms
                      </span>
                    )}
                  </div>

                  {activeSubrun?.sql && <SqlCodeBlock sql={activeSubrun.sql} />}

                  {activeSubrun && activeSubrun.attempts.length > 1 && (
                    <div
                      className="ml-1.5 space-y-3 border-l-[1.5px] pl-4"
                      style={{ borderColor: "var(--border)" }}
                    >
                      <div className="text-xs font-medium" style={{ color: "var(--text-log)" }}>
                        自动纠错轨迹（{activeSubrun.attempts.length} 轮）
                      </div>
                      {activeSubrun.attempts.map((att) => (
                        <div key={att.round} className="space-y-1.5">
                          <div className="flex items-center gap-2 text-xs font-medium">
                            <span style={{ color: "var(--text)" }}>第 {att.round + 1} 轮</span>
                            <span
                              className="rounded-md px-1.5 py-0.5 text-[11px]"
                              style={{
                                background: att.error ? "var(--danger-soft)" : "var(--ok-soft)",
                                color: att.error ? "var(--danger)" : "var(--ok)",
                              }}
                            >
                              {att.error ? "拦截 / 重修" : "通过"}
                            </span>
                          </div>
                          {att.error && (
                            <div className="text-xs" style={{ color: "var(--danger)" }}>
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
                <SemanticsTimeline retrieval={retrieval} compressionPct={compressionPct} />
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
