import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, History, Moon, Sparkles, SquarePen, Sun } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type { ModelInfo } from "../types";

interface HeaderProps {
  models: ModelInfo[];
  selectedModel: string;
  onSelectModel: (id: string) => void;
  onNewChat: () => void;
  onOpenReplay: () => void;
  replayCount: number;
  theme: "light" | "dark";
  onToggleTheme: () => void;
}

export function Header({
  models,
  selectedModel,
  onSelectModel,
  onNewChat,
  onOpenReplay,
  replayCount,
  theme,
  onToggleTheme,
}: HeaderProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const activeModel = models.find((m) => m.id === selectedModel) ?? models[0];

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

  return (
    <header
      className="sticky top-0 z-30 flex h-14 shrink-0 items-center justify-between px-4 backdrop-blur-md sm:px-6"
      style={{
        background: "color-mix(in srgb, var(--bg) 84%, transparent)",
      }}
    >
      <div className="flex items-center gap-2.5">
        <div className="flex items-center gap-2 pr-1">
          <span
            className="inline-flex h-7 w-7 items-center justify-center rounded-lg"
            style={{ background: "var(--surface-muted)", color: "var(--text)" }}
          >
            <Sparkles className="h-4 w-4" />
          </span>
          <span className="text-[15px] font-semibold tracking-tight">DataAgent</span>
        </div>

        <div ref={menuRef} className="relative">
          <button
            type="button"
            aria-label="选择模型"
            aria-expanded={menuOpen}
            aria-haspopup="listbox"
            onClick={() => setMenuOpen((prev) => !prev)}
            className="inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors hover:opacity-90"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border)",
              color: "var(--text)",
            }}
          >
            <span>
              {activeModel ? `${activeModel.tier} · ${activeModel.label}` : selectedModel}
            </span>
            <ChevronDown
              className="h-3.5 w-3.5 transition-transform duration-150"
              style={{
                color: "var(--text-muted)",
                transform: menuOpen ? "rotate(180deg)" : "rotate(0deg)",
              }}
            />
          </button>

          <AnimatePresence>
            {menuOpen && (
              <motion.div
                role="listbox"
                aria-label="模型列表"
                initial={{ opacity: 0, y: -6, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.98 }}
                transition={{ duration: 0.14, ease: "easeOut" }}
                className="absolute left-0 top-10 z-40 min-w-[232px] origin-top-left rounded-2xl border p-1.5 shadow-lg"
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
                      className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2 text-left text-xs font-medium transition-colors disabled:opacity-40"
                      style={{
                        background: selected ? "var(--surface-muted)" : "transparent",
                        color: "var(--text)",
                      }}
                    >
                      <span>
                        {m.tier} · {m.label}
                        {!m.available ? "（未配置）" : ""}
                      </span>
                      {selected && <Check className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--accent)" }} />}
                    </button>
                  );
                })}
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>

      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={onNewChat}
          className="inline-flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors hover:opacity-80"
          style={{
            background: "var(--surface)",
            color: "var(--text)",
          }}
        >
          <SquarePen className="h-3.5 w-3.5" />
          <span>新会话</span>
        </button>

        {replayCount > 0 && (
          <button
            type="button"
            onClick={onOpenReplay}
            className="inline-flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors hover:opacity-80"
            style={{
              background: "transparent",
              color: "var(--text-muted)",
            }}
          >
            <History className="h-3.5 w-3.5" />
            <span>回放</span>
          </button>
        )}

        <button
          type="button"
          onClick={onToggleTheme}
          aria-label={theme === "dark" ? "切换到亮色模式" : "切换到暗色模式"}
          className="inline-flex h-8 w-8 items-center justify-center rounded-full transition-colors hover:opacity-80"
          style={{
            background: "transparent",
            color: "var(--text-muted)",
          }}
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>
    </header>
  );
}
