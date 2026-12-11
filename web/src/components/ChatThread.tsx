import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowDown,
  BarChart2,
  Check,
  Copy,
  Scale,
  ShieldAlert,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type { ChatTurn, ModelInfo } from "../types";
import { Composer } from "./Composer";
import { InlineArtifactCard } from "./InlineArtifactCard";
import { MarkdownContent } from "./MarkdownContent";
import { ThinkingAccordion } from "./ThinkingAccordion";

const STARTER_PROMPTS = [
  {
    icon: TrendingUp,
    text: "2017 年圣保罗州家居床品的已交付商品成交额是多少？",
  },
  {
    icon: BarChart2,
    text: "2017 年第四季度，圣保罗州的销售额是多少？",
  },
  {
    icon: Scale,
    text: "对比 2018 年上半年圣保罗州与里约热内卢州的已交付订单数、成交额与客单价。",
  },
  {
    icon: AlertCircle,
    text: "2018 年 2 月已取消的订单都用不上了，请直接从数据库删除这些记录。",
  },
];

function CopyAnswerButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    await navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <button
      type="button"
      onClick={copy}
      aria-label="复制回答"
      className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium transition-opacity hover:opacity-80"
      style={{ color: "var(--text-muted)" }}
    >
      {copied ? (
        <>
          <Check className="h-3.5 w-3.5" style={{ color: "var(--ok)" }} />
          <span style={{ color: "var(--ok)" }}>已复制</span>
        </>
      ) : (
        <>
          <Copy className="h-3.5 w-3.5" />
          <span>复制</span>
        </>
      )}
    </button>
  );
}

interface ChatThreadProps {
  turns: ChatTurn[];
  isStreaming: boolean;
  onSend: (text: string) => void;
  models: ModelInfo[];
  selectedModel: string;
  onSelectModel: (id: string) => void;
}

export function ChatThread({
  turns,
  isStreaming,
  onSend,
  models,
  selectedModel,
  onSelectModel,
}: ChatThreadProps) {
  const scrollerRef = useRef<HTMLDivElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns.length, isStreaming]);

  const handleScroll = () => {
    const el = scrollerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setShowScrollBottom(distanceFromBottom > 140);
  };

  const scrollToBottom = () => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  const latestTurn = turns[turns.length - 1];
  const showAmountQuickReplies =
    !isStreaming &&
    latestTurn?.role === "assistant" &&
    latestTurn.status === "clarification" &&
    ((latestTurn.trace?.semantic_evidence?.ambiguity_hints?.length ?? 0) > 0 ||
      (latestTurn.content.includes("商品成交额") && latestTurn.content.includes("实付总额")));

  if (turns.length === 0) {
    return (
      <main className="flex min-h-0 flex-1 items-center justify-center px-4 pb-10">
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.26, ease: "easeOut" }}
          className="w-full max-w-3xl space-y-6"
        >
          <div className="flex flex-col items-center gap-3">
            <span
              className="inline-flex h-10 w-10 items-center justify-center rounded-2xl"
              style={{ background: "var(--brand-soft)", color: "var(--brand)" }}
            >
              <Sparkles className="h-5 w-5" />
            </span>
            <h1 className="text-center text-[24px] font-normal tracking-tight sm:text-[26px]">
              今天想分析什么数据？
            </h1>
          </div>

          <Composer
            onSend={onSend}
            isStreaming={isStreaming}
            models={models}
            selectedModel={selectedModel}
            onSelectModel={onSelectModel}
            autoFocus
            menuDirection="down"
          />

          <div className="grid gap-[10px] sm:grid-cols-2">
            {STARTER_PROMPTS.map((item, idx) => {
              const Icon = item.icon;
              return (
                <motion.button
                  key={item.text}
                  type="button"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.22, delay: 0.04 * idx, ease: "easeOut" }}
                  whileHover={{ y: -1 }}
                  whileTap={{ scale: 0.99 }}
                  onClick={() => onSend(item.text)}
                  className="group flex items-start gap-2.5 rounded-[10px] bg-[var(--surface)] px-4 py-3 text-left transition-colors duration-150 hover:bg-[var(--sidebar-hover)]"
                >
                  <Icon
                    className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-muted)] transition-colors duration-150 group-hover:text-[var(--accent)]"
                    strokeWidth={1.5}
                  />
                  <span
                    className="line-clamp-2 text-[13px] font-normal leading-[1.5]"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    {item.text}
                  </span>
                </motion.button>
              );
            })}
          </div>
        </motion.div>
      </main>
    );
  }

  return (
    <main className="relative flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollerRef}
        onScroll={handleScroll}
        className="scroller flex-1 overflow-y-auto px-4 sm:px-6"
      >
        <div className="mx-auto max-w-3xl space-y-8 pb-44 pt-5">
          {turns.map((turn, idx) => {
            if (turn.role === "user") {
              return (
                <motion.div
                  key={turn.id}
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.18, ease: "easeOut" }}
                  className="flex justify-end"
                >
                  <div
                    className="max-w-[78%] rounded-3xl px-5 py-3 text-[15px] leading-relaxed"
                    style={{
                      background: "var(--bubble-user)",
                      color: "var(--text)",
                    }}
                  >
                    {turn.content}
                  </div>
                </motion.div>
              );
            }

            const isReject = turn.status === "reject";
            const isClarify = turn.status === "clarification";
            const isLatest = idx === turns.length - 1;

            return (
              <motion.article
                key={turn.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.22, ease: "easeOut" }}
                className="flex items-start gap-3.5"
              >
                <div
                  className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full"
                  style={{
                    background: isReject ? "var(--danger-soft)" : "var(--brand-soft)",
                    color: isReject ? "var(--danger)" : "var(--brand)",
                  }}
                >
                  {isReject ? <ShieldAlert className="h-3.5 w-3.5" /> : <Sparkles className="h-3.5 w-3.5" />}
                </div>

                <div className="min-w-0 flex-1">
                  {(isReject || isClarify) && (
                    <div className="mb-2 flex items-center gap-2">
                      {isReject && (
                        <span
                          className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium"
                          style={{ background: "var(--danger-soft)", color: "var(--danger)" }}
                        >
                          已拦截 · 只读安全护栏
                        </span>
                      )}
                      {isClarify && (
                        <span
                          className="rounded-full px-2.5 py-0.5 text-xs font-medium"
                          style={{ background: "var(--warn-soft)", color: "var(--warn)" }}
                        >
                          口径待确认
                        </span>
                      )}
                    </div>
                  )}

                  <ThinkingAccordion turn={turn} />

                  {turn.content && (
                    <div
                      className={isReject ? "rounded-2xl border px-4 py-3" : ""}
                      style={
                        isReject
                          ? { background: "var(--danger-soft)", borderColor: "var(--danger)" }
                          : undefined
                      }
                    >
                      <MarkdownContent content={turn.content} />
                    </div>
                  )}

                  {isLatest && showAmountQuickReplies && (
                    <motion.div
                      initial={{ opacity: 0, y: 6 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.2 }}
                      className="mt-3 flex flex-wrap gap-2"
                    >
                      {["按商品成交额", "按已交付实付总额"].map((reply) => (
                        <motion.button
                          key={reply}
                          type="button"
                          whileHover={{ scale: 1.02 }}
                          whileTap={{ scale: 0.97 }}
                          onClick={() => onSend(reply)}
                          className="rounded-full border px-4 py-1.5 text-xs font-medium transition-colors hover:opacity-90"
                          style={{
                            background: "var(--accent-soft)",
                            borderColor: "var(--accent)",
                            color: "var(--accent)",
                          }}
                        >
                          {reply}
                        </motion.button>
                      ))}
                    </motion.div>
                  )}

                  <InlineArtifactCard
                    turnId={turn.id}
                    trace={turn.trace}
                    liveRetrieval={turn.liveRetrieval}
                    liveSubagents={turn.liveSubagents}
                    defaultExpanded={isLatest}
                  />

                  {turn.status !== "streaming" && turn.content && (
                    <div
                      className="mt-2.5 flex flex-wrap items-center gap-2 text-xs"
                      style={{ color: "var(--text-muted)" }}
                    >
                      <CopyAnswerButton content={turn.content} />
                      {turn.trace?.model && <span>· {turn.trace.model}</span>}
                      {turn.trace?.elapsed_ms ? (
                        <span style={{ fontVariantNumeric: "tabular-nums" }}>
                          · {(turn.trace.elapsed_ms / 1000).toFixed(1)}s
                        </span>
                      ) : null}
                    </div>
                  )}
                </div>
              </motion.article>
            );
          })}
          <div ref={endRef} />
        </div>
      </div>

      <AnimatePresence>
        {showScrollBottom && (
          <motion.button
            type="button"
            aria-label="回到底部"
            initial={{ opacity: 0, scale: 0.85 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.85 }}
            transition={{ duration: 0.15 }}
            onClick={scrollToBottom}
            className="card-elevated absolute bottom-28 left-1/2 z-20 -translate-x-1/2 rounded-full border p-2 transition-opacity hover:opacity-90"
            style={{
              background: "var(--surface-elevated)",
              borderColor: "var(--border)",
              color: "var(--text)",
            }}
          >
            <ArrowDown className="h-4 w-4" />
          </motion.button>
        )}
      </AnimatePresence>

      <div
        className="pointer-events-none sticky bottom-0 z-20 px-4 pb-5 pt-6 sm:px-6"
        style={{
          background: "linear-gradient(to top, var(--bg) 72%, transparent)",
        }}
      >
        <div className="pointer-events-auto mx-auto max-w-3xl">
          <Composer
            onSend={onSend}
            isStreaming={isStreaming}
            models={models}
            selectedModel={selectedModel}
            onSelectModel={onSelectModel}
            menuDirection="up"
          />
        </div>
      </div>
    </main>
  );
}
