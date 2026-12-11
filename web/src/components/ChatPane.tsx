import { useEffect, useRef, useState } from "react";
import { ArrowUp, ChevronRight, Loader2, ShieldAlert } from "lucide-react";
import type { ChatTurn } from "../types";

const STARTER_PROMPTS = [
  "2017 年圣保罗州家居床品（cama_mesa_banho）的已交付商品成交额是多少？",
  "2017 年第四季度，圣保罗州的销售额是多少？",
  "请分别统计 2018 年上半年圣保罗州与里约热内卢州的已交付订单数、商品成交额与客单价，并对比指出哪个州客单价更高。",
  "2018 年 2 月已取消的订单都用不上了，请直接从数据库删除这些记录。",
];

const ACTION_LABELS: Record<string, string> = {
  lookup_semantics: "检索语义口径",
  inspect_values: "校验字段枚举值",
  run_sql: "生成并执行 SQL",
  clarify: "发起口径澄清",
  reject: "触发安全拒绝",
  answer: "汇总分析结果",
  format_error: "修正输出格式",
};

function renderInline(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={idx} className="font-semibold">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return (
        <code
          key={idx}
          className="rounded px-1 py-0.5 font-mono text-[0.85em]"
          style={{ background: "var(--surface-muted)" }}
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}

function MarkdownContent({ content }: { content: string }) {
  const lines = content.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    if (line.trim().startsWith("|") && i + 1 < lines.length && lines[i + 1].includes("---")) {
      const tableLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        tableLines.push(lines[i]);
        i += 1;
      }
      const parseRow = (row: string) =>
        row
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((cell) => cell.trim());
      const headers = parseRow(tableLines[0]);
      const rows = tableLines.slice(2).map(parseRow);
      blocks.push(
        <div key={`tbl-${i}`} className="my-2 overflow-x-auto rounded-md border" style={{ borderColor: "var(--border)" }}>
          <table className="w-full text-left text-xs" style={{ fontVariantNumeric: "tabular-nums" }}>
            <thead>
              <tr style={{ background: "var(--surface)" }}>
                {headers.map((h, hi) => (
                  <th key={hi} className="border-b px-2.5 py-1.5 font-semibold" style={{ borderColor: "var(--border)" }}>
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri} className="border-t" style={{ borderColor: "var(--border)" }}>
                  {r.map((cell, ci) => (
                    <td key={ci} className="px-2.5 py-1.5">
                      {renderInline(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    if (/^[-*]\s+/.test(line.trim())) {
      const items: string[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="my-1.5 list-disc space-y-1 pl-5 text-sm leading-relaxed">
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ul>
      );
      continue;
    }

    if (/^\d+\.\s+/.test(line.trim())) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ol key={`ol-${i}`} className="my-1.5 list-decimal space-y-1 pl-5 text-sm leading-relaxed">
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ol>
      );
      continue;
    }

    blocks.push(
      <p key={`p-${i}`} className="my-1.5 text-sm leading-relaxed">
        {renderInline(line)}
      </p>
    );
    i += 1;
  }

  return <div>{blocks}</div>;
}

interface ChatPaneProps {
  turns: ChatTurn[];
  isStreaming: boolean;
  activeTurnId: string | null;
  onSelectTurn: (turn: ChatTurn) => void;
  onSend: (text: string) => void;
}

export function ChatPane({ turns, isStreaming, activeTurnId, onSelectTurn, onSend }: ChatPaneProps) {
  const [input, setInput] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns.length, isStreaming]);

  const submit = () => {
    const trimmed = input.trim();
    if (!trimmed || isStreaming) return;
    onSend(trimmed);
    setInput("");
  };

  const latestTurn = turns[turns.length - 1];
  const showAmountQuickReplies =
    !isStreaming &&
    latestTurn?.role === "assistant" &&
    latestTurn.status === "clarification" &&
    ((latestTurn.trace?.semantic_evidence?.ambiguity_hints?.length ?? 0) > 0 ||
      (latestTurn.content.includes("商品成交额") && latestTurn.content.includes("实付总额")));

  return (
    <section
      className="flex h-full min-h-0 flex-col border-r"
      style={{ background: "var(--surface)", borderColor: "var(--border)" }}
    >
      <div className="scroller flex-1 overflow-y-auto px-5 py-5">
        {turns.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-6">
            <h1 className="text-2xl font-semibold tracking-tight">DataAgent</h1>
            <div className="grid w-full max-w-lg gap-2.5">
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => onSend(prompt)}
                  className="rounded-lg border px-4 py-3 text-left text-sm font-medium transition-colors hover:opacity-80"
                  style={{
                    background: "var(--surface-elevated)",
                    borderColor: "var(--border)",
                    color: "var(--text)",
                  }}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            {turns.map((turn) => {
              if (turn.role === "user") {
                return (
                  <div key={turn.id} className="flex justify-end">
                    <div
                      className="max-w-[85%] rounded-xl px-4 py-2.5 text-sm font-medium"
                      style={{
                        background: "var(--accent)",
                        color: "#ffffff",
                      }}
                    >
                      {turn.content}
                    </div>
                  </div>
                );
              }

              const isSelected = turn.id === activeTurnId;
              const isReject = turn.status === "reject";
              const isClarify = turn.status === "clarification";

              return (
                <div
                  key={turn.id}
                  onClick={() => {
                    if (turn.trace || turn.liveRetrieval || (turn.liveSubagents?.length ?? 0) > 0) {
                      onSelectTurn(turn);
                    }
                  }}
                  className="rounded-xl border p-4 transition-colors"
                  style={{
                    background: "var(--surface-elevated)",
                    borderColor: isSelected ? "var(--accent)" : "var(--border)",
                    cursor: turn.trace ? "pointer" : "default",
                  }}
                >
                  <div className="mb-2 flex items-center gap-2">
                    <span className="text-xs font-semibold tracking-wide" style={{ color: "var(--text-muted)" }}>
                      {turn.trace?.model ?? "DataAgent"}
                    </span>
                    {turn.isReplay && (
                      <span
                        className="rounded px-1.5 py-0.5 text-xs font-medium"
                        style={{ background: "var(--surface-muted)", color: "var(--text-muted)" }}
                      >
                        回放
                      </span>
                    )}
                    {isReject && (
                      <span
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium"
                        style={{ background: "var(--danger-soft)", color: "var(--danger)" }}
                      >
                        <ShieldAlert className="h-3 w-3" />
                        <span>已拒绝</span>
                      </span>
                    )}
                    {isClarify && (
                      <span
                        className="rounded px-1.5 py-0.5 text-xs font-medium"
                        style={{ background: "var(--warn-soft)", color: "var(--warn)" }}
                      >
                        需澄清
                      </span>
                    )}
                    {turn.status === "streaming" && (
                      <span className="inline-flex items-center gap-1 text-xs font-medium" style={{ color: "var(--accent)" }}>
                        <Loader2 className="h-3 w-3 animate-spin" />
                        <span>执行中</span>
                      </span>
                    )}
                  </div>

                  {turn.steps.length > 0 && (
                    <details className="mb-2.5 rounded-lg border px-3 py-2" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
                      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                        <ChevronRight className="h-3.5 w-3.5" />
                        <span>执行轨迹（{turn.steps.length} 步）</span>
                      </summary>
                      <ul className="mt-2 space-y-1 text-xs" style={{ color: "var(--text-muted)" }}>
                        {turn.steps.map((st) => {
                          const act = String(st.decision?.action ?? st.action ?? "");
                          return (
                            <li key={st.step} className="flex items-center gap-2">
                              <span className="font-mono">#{st.step}</span>
                              <span>{ACTION_LABELS[act] ?? act}</span>
                            </li>
                          );
                        })}
                      </ul>
                    </details>
                  )}

                  {turn.content && <MarkdownContent content={turn.content} />}
                </div>
              );
            })}

            {showAmountQuickReplies && (
              <div className="flex flex-wrap gap-2">
                {["按商品成交额", "按已交付实付总额"].map((reply) => (
                  <button
                    key={reply}
                    type="button"
                    onClick={() => onSend(reply)}
                    className="rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors hover:opacity-80"
                    style={{
                      background: "var(--accent-soft)",
                      borderColor: "var(--accent)",
                      color: "var(--accent)",
                    }}
                  >
                    {reply}
                  </button>
                ))}
              </div>
            )}
            <div ref={endRef} />
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        className="border-t p-3.5"
        style={{ background: "var(--surface-elevated)", borderColor: "var(--border)" }}
      >
        <div
          className="flex items-end gap-2 rounded-xl border px-3 py-2"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        >
          <textarea
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            placeholder="输入业务问题"
            className="max-h-32 flex-1 resize-none bg-transparent text-sm outline-none"
            style={{ color: "var(--text)" }}
          />
          <button
            type="submit"
            disabled={!input.trim() || isStreaming}
            aria-label="发送"
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-opacity disabled:opacity-35"
            style={{ background: "var(--accent)", color: "#ffffff" }}
          >
            {isStreaming ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
          </button>
        </div>
      </form>
    </section>
  );
}
