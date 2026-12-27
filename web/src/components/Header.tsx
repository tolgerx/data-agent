import { History, Moon, PanelLeftOpen, SquarePen, Sun } from "lucide-react";

interface HeaderProps {
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  onNewChat: () => void;
  onOpenReplay: () => void;
  replayCount: number;
  activeTitle: string | null;
  isReplayView: boolean;
  theme: "light" | "dark";
  onToggleTheme: () => void;
}

export function Header({
  sidebarOpen,
  onOpenSidebar,
  onNewChat,
  onOpenReplay,
  replayCount,
  activeTitle,
  isReplayView,
  theme,
  onToggleTheme,
}: HeaderProps) {
  return (
    <header
      className="sticky top-0 z-20 flex h-12 shrink-0 items-center justify-between px-4 backdrop-blur-md sm:px-6"
      style={{
        background: "color-mix(in srgb, var(--bg) 85%, transparent)",
      }}
    >
      <div className="flex min-w-0 items-center gap-2">
        {!sidebarOpen && (
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={onOpenSidebar}
              aria-label="展开侧边栏"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-[var(--surface)]"
              style={{ color: "var(--text-muted)" }}
            >
              <PanelLeftOpen className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={onNewChat}
              aria-label="新建会话"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-[var(--surface)]"
              style={{ color: "var(--text-muted)" }}
            >
              <SquarePen className="h-4 w-4" />
            </button>
          </div>
        )}

        {activeTitle && (
          <span
            className="truncate text-sm font-medium"
            style={{ color: "var(--text-muted)" }}
          >
            {activeTitle}
          </span>
        )}
      </div>

      <div className="flex items-center gap-2">
        {isReplayView && (
          <span
            className="rounded-full px-2.5 py-0.5 text-[11px] font-medium"
            style={{ background: "var(--surface-muted)", color: "var(--text-muted)" }}
          >
            回放模式
          </span>
        )}
        {!sidebarOpen && replayCount > 0 && (
          <button
            type="button"
            onClick={onOpenReplay}
            className="inline-flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors hover:bg-[var(--surface)]"
            style={{ color: "var(--text-muted)" }}
          >
            <History className="h-3.5 w-3.5" />
            <span>回放</span>
          </button>
        )}
        <button
          type="button"
          onClick={onToggleTheme}
          aria-label={theme === "dark" ? "切换至亮色模式" : "切换至暗色模式"}
          title={theme === "dark" ? "切换至亮色模式" : "切换至暗色模式"}
          aria-pressed={theme === "dark"}
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-[var(--surface)]"
          style={{ color: "var(--text-muted)" }}
        >
          {theme === "dark" ? (
            <Sun className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Moon className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
      </div>
    </header>
  );
}
