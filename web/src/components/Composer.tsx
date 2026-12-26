import { useEffect, useRef, useState } from "react";
import { ArrowUp, Check, ChevronDown, Square } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type { ModelInfo } from "../types";

interface ComposerProps {
  onSend: (text: string) => void;
  onStop: () => void;
  isStreaming: boolean;
  models: ModelInfo[];
  selectedModel: string;
  onSelectModel: (id: string) => void;
  autoFocus?: boolean;
  menuDirection?: "up" | "down";
}

export function Composer({
  onSend,
  onStop,
  isStreaming,
  models,
  selectedModel,
  onSelectModel,
  autoFocus = false,
  menuDirection = "up",
}: ComposerProps) {
  const [input, setInput] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const activeModel = models.find((m) => m.id === selectedModel) ?? models[0];

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [input]);

  useEffect(() => {
    if (autoFocus) {
      textareaRef.current?.focus();
    }
  }, [autoFocus]);

  useEffect(() => {
    if (!menuOpen) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen]);

  const submit = () => {
    const trimmed = input.trim();
    if (!trimmed || isStreaming) return;
    onSend(trimmed);
    setInput("");
  };

  const canSend = Boolean(input.trim()) && !isStreaming;

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="w-full"
    >
      <div
        className="composer-elevated rounded-[24px] border px-4 pb-2.5 pt-3 transition-colors focus-within:border-[var(--border-strong)]"
        style={{
          background: "var(--surface-elevated)",
          borderColor: "var(--border)",
        }}
      >
        <textarea
          ref={textareaRef}
          rows={1}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder="输入业务问题"
          aria-label="输入业务问题"
          className="composer-input scroller max-h-40 min-h-[28px] w-full resize-none bg-transparent text-[15px] leading-relaxed outline-none"
          style={{ color: "var(--text)" }}
        />

        <div className="mt-2 flex items-center justify-between gap-2">
          <div />

          <div className="flex items-center gap-2">
            {models.length <= 1 ? (
              <span
                className="inline-flex h-8 items-center px-2.5 text-xs font-medium"
                style={{ color: "var(--text-muted)" }}
              >
                {activeModel
                  ? `${activeModel.label}${!activeModel.available ? "（未配置）" : ""}`
                  : selectedModel}
              </span>
            ) : (
              <div ref={menuRef} className="relative">
                <button
                  type="button"
                  aria-label="选择模型"
                  aria-expanded={menuOpen}
                  aria-haspopup="listbox"
                  disabled={isStreaming}
                  onClick={() => setMenuOpen((prev) => !prev)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium transition-colors hover:bg-[var(--surface)] disabled:opacity-50"
                  style={{ color: "var(--text-muted)" }}
                >
                  <span>
                    {activeModel ? `${activeModel.tier} · ${activeModel.label}` : selectedModel}
                  </span>
                  <ChevronDown
                    className="h-3.5 w-3.5 transition-transform duration-150"
                    style={{
                      transform: menuOpen ? "rotate(180deg)" : "rotate(0deg)",
                    }}
                  />
                </button>

                <AnimatePresence>
                  {menuOpen && (
                    <motion.div
                      role="listbox"
                      aria-label="模型列表"
                      initial={{ opacity: 0, y: menuDirection === "up" ? 6 : -6, scale: 0.98 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: menuDirection === "up" ? 4 : -4, scale: 0.98 }}
                      transition={{ duration: 0.14, ease: "easeOut" }}
                      className={`card-elevated absolute right-0 z-40 min-w-[236px] rounded-2xl border p-1.5 ${
                        menuDirection === "up" ? "bottom-10 origin-bottom-right" : "top-10 origin-top-right"
                      }`}
                      style={{
                        background: "var(--surface-elevated)",
                        borderColor: "var(--border)",
                      }}
                    >
                      {models.map((m) => {
                        const selected = m.id === selectedModel;
                        return (
                          <button
                            key={m.id}
                            type="button"
                            role="option"
                            aria-selected={selected}
                            disabled={!m.available}
                            onClick={() => {
                              onSelectModel(m.id);
                              setMenuOpen(false);
                            }}
                            className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left text-xs font-medium transition-colors hover:bg-[var(--surface)] disabled:opacity-40"
                            style={{
                              background: selected ? "var(--surface)" : undefined,
                              color: "var(--text)",
                            }}
                          >
                            <span>
                              {m.tier} · {m.label}
                              {!m.available ? "（未配置）" : ""}
                            </span>
                            {selected && (
                              <Check className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--brand)" }} />
                            )}
                          </button>
                        );
                      })}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            )}

            <motion.button
              type={isStreaming ? "button" : "submit"}
              onClick={isStreaming ? onStop : undefined}
              disabled={!canSend && !isStreaming}
              aria-label={isStreaming ? "停止查询" : "发送"}
              whileHover={canSend ? { scale: 1.05 } : undefined}
              whileTap={canSend ? { scale: 0.94 } : undefined}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors"
              style={{
                background:
                  canSend || isStreaming ? "var(--btn-submit-bg)" : "var(--btn-submit-disabled)",
                color:
                  canSend || isStreaming
                    ? "var(--btn-submit-text)"
                    : "var(--btn-submit-disabled-text)",
              }}
            >
              {isStreaming ? (
                <Square className="h-3.5 w-3.5 fill-current" />
              ) : (
                <ArrowUp className="h-4 w-4" />
              )}
            </motion.button>
          </div>
        </div>
      </div>
    </form>
  );
}
