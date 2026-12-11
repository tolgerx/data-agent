import { History, Moon, Plus, Sun } from "lucide-react";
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
  return (
    <header
      className="flex h-12 shrink-0 items-center justify-between border-b px-4"
      style={{
        background: "var(--surface-elevated)",
        borderColor: "var(--border)",
      }}
    >
      <div className="flex items-center gap-3">
        <span className="text-base font-semibold tracking-tight">DataAgent</span>
        <select
          aria-label="选择模型"
          value={selectedModel}
          onChange={(e) => onSelectModel(e.target.value)}
          className="h-8 rounded-md border px-2.5 text-sm font-medium outline-none"
          style={{
            background: "var(--surface)",
            borderColor: "var(--border)",
            color: "var(--text)",
          }}
        >
          {models.map((m) => (
            <option key={m.id} value={m.id} disabled={!m.available}>
              {m.tier} · {m.label}
              {!m.available ? "（未配置）" : ""}
            </option>
          ))}
        </select>
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={onNewChat}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm font-medium transition-colors hover:opacity-80"
          style={{
            background: "var(--surface)",
            borderColor: "var(--border)",
            color: "var(--text)",
          }}
        >
          <Plus className="h-3.5 w-3.5" />
          <span>新会话</span>
        </button>

        {replayCount > 0 && (
          <button
            type="button"
            onClick={onOpenReplay}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm font-medium transition-colors hover:opacity-80"
            style={{
              background: "transparent",
              borderColor: "var(--border)",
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
          className="inline-flex h-8 w-8 items-center justify-center rounded-md border transition-colors hover:opacity-80"
          style={{
            background: "var(--surface)",
            borderColor: "var(--border)",
            color: "var(--text)",
          }}
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>
    </header>
  );
}
