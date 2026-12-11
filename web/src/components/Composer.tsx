import { useEffect, useRef, useState } from "react";
import { ArrowUp, Loader2 } from "lucide-react";
import { motion } from "motion/react";

interface ComposerProps {
  onSend: (text: string) => void;
  isStreaming: boolean;
  autoFocus?: boolean;
}

export function Composer({ onSend, isStreaming, autoFocus = false }: ComposerProps) {
  const [input, setInput] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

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
        className="flex items-end gap-2.5 rounded-[26px] border px-4 py-2.5 shadow-sm transition-shadow focus-within:shadow-md"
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
          className="scroller max-h-40 min-h-[26px] flex-1 resize-none bg-transparent py-1 text-[15px] leading-relaxed outline-none placeholder:opacity-60"
          style={{ color: "var(--text)" }}
        />

        <motion.button
          type="submit"
          disabled={!canSend && !isStreaming}
          aria-label="发送"
          whileHover={canSend ? { scale: 1.04 } : undefined}
          whileTap={canSend ? { scale: 0.94 } : undefined}
          className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-opacity disabled:opacity-25"
          style={{
            background: "var(--ink-btn)",
            color: "var(--ink-btn-text)",
          }}
        >
          {isStreaming ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
        </motion.button>
      </div>
    </form>
  );
}
