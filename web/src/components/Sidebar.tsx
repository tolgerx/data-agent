import { useEffect, useMemo, useRef, useState } from "react";
import {
  History,
  LogOut,
  MessageSquare,
  Moon,
  PanelLeftClose,
  Pencil,
  Plus,
  Sun,
  Trash2,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type { SessionSummary } from "../types";
import { BrandMark } from "./BrandMark";

interface SidebarProps {
  open: boolean;
  onCollapse: () => void;
  sessions: SessionSummary[];
  activeSessionId: string | null;
  onSelectSession: (id: string) => void;
  onNewChat: () => void;
  onRenameSession: (id: string, title: string) => void;
  onDeleteSession: (id: string) => void;
  onOpenReplay: () => void;
  replayCount: number;
  theme: "light" | "dark";
  onToggleTheme: () => void;
  disabled?: boolean;
  showLogout?: boolean;
  onLogout?: () => void;
}

function groupSessionsByDate(sessions: SessionSummary[]): { label: string; items: SessionSummary[] }[] {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const sevenDaysAgo = startOfToday - 6 * 24 * 60 * 60 * 1000;

  const today: SessionSummary[] = [];
  const week: SessionSummary[] = [];
  const earlier: SessionSummary[] = [];

  for (const s of sessions) {
    const ts = Date.parse(s.updated_at || s.created_at || "");
    if (!Number.isNaN(ts) && ts >= startOfToday) {
      today.push(s);
    } else if (!Number.isNaN(ts) && ts >= sevenDaysAgo) {
      week.push(s);
    } else {
      earlier.push(s);
    }
  }

  const groups: { label: string; items: SessionSummary[] }[] = [];
  if (today.length > 0) groups.push({ label: "今天", items: today });
  if (week.length > 0) groups.push({ label: "近 7 天", items: week });
  if (earlier.length > 0) groups.push({ label: "更早", items: earlier });
  return groups;
}

function SidebarContent({
  onCollapse,
  sessions,
  activeSessionId,
  onSelectSession,
  onNewChat,
  onRenameSession,
  onDeleteSession,
  onOpenReplay,
  replayCount,
  theme,
  onToggleTheme,
  disabled = false,
  showLogout = false,
  onLogout,
}: Omit<SidebarProps, "open">) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const editInputRef = useRef<HTMLInputElement>(null);

  const groups = useMemo(() => groupSessionsByDate(sessions), [sessions]);

  useEffect(() => {
    if (editingId) {
      editInputRef.current?.focus();
      editInputRef.current?.select();
    }
  }, [editingId]);

  const commitRename = (id: string) => {
    const trimmed = draftTitle.trim();
    setEditingId(null);
    if (!trimmed) return;
    const orig = sessions.find((s) => s.id === id);
    if (orig && orig.title !== trimmed) {
      onRenameSession(id, trimmed);
    }
  };

  return (
    <div
      className="flex h-full w-[264px] flex-col border-r"
      style={{
        background: "var(--sidebar-bg)",
        borderColor: "var(--border)",
        color: "var(--text)",
      }}
    >
      <div className="flex h-12 shrink-0 items-center justify-between px-4">
        <div className="group inline-flex cursor-default select-none items-center gap-2">
          <BrandMark size={22} />
          <span className="text-[17px] font-medium tracking-tight">DataAgent</span>
        </div>

        <button
          type="button"
          onClick={onCollapse}
          aria-label="收起侧边栏"
          className="inline-flex h-7 w-7 items-center justify-center rounded-lg transition-colors hover:bg-[var(--sidebar-hover)]"
          style={{ color: "var(--text-muted)" }}
        >
          <PanelLeftClose className="h-4 w-4" />
        </button>
      </div>

      <div className="px-2.5 pb-2 pt-0.5">
        <button
          type="button"
          disabled={disabled}
          onClick={onNewChat}
          className="flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm font-medium transition-colors hover:bg-[var(--sidebar-hover)] disabled:opacity-50"
          style={{ color: "var(--text)" }}
        >
          <Plus className="h-4 w-4 shrink-0" style={{ color: "var(--text-muted)" }} />
          <span>新建会话</span>
        </button>
      </div>

      <nav aria-label="历史对话" className="scroller flex-1 overflow-y-auto px-2.5 py-1">
        {groups.length === 0 ? (
          <div className="px-2 py-8 text-center text-xs font-medium" style={{ color: "var(--text-muted)" }}>
            暂无历史对话
          </div>
        ) : (
          <div className="space-y-4">
            {groups.map((group) => (
              <div key={group.label}>
                <div
                  className="px-2 pb-1 text-[11px] font-medium tracking-wide"
                  style={{ color: "var(--text-muted)" }}
                >
                  {group.label}
                </div>
                <ul className="space-y-0.5">
                  {group.items.map((item) => {
                    const isActive = item.id === activeSessionId;
                    const isEditing = item.id === editingId;
                    return (
                      <li key={item.id}>
                        <div
                          className="group relative flex h-9 items-center rounded-xl px-2.5 transition-colors hover:bg-[var(--sidebar-hover)]"
                          style={{
                            background: isActive ? "var(--sidebar-active)" : undefined,
                          }}
                        >
                          {isEditing ? (
                            <input
                              ref={editInputRef}
                              type="text"
                              value={draftTitle}
                              onChange={(e) => setDraftTitle(e.target.value)}
                              onBlur={() => commitRename(item.id)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  e.preventDefault();
                                  commitRename(item.id);
                                } else if (e.key === "Escape") {
                                  setEditingId(null);
                                }
                              }}
                              className="w-full rounded-md border px-2 py-0.5 text-xs outline-none"
                              style={{
                                background: "var(--surface-elevated)",
                                borderColor: "var(--border-strong)",
                                color: "var(--text)",
                              }}
                            />
                          ) : (
                            <>
                              <button
                                type="button"
                                disabled={disabled}
                                onClick={() => onSelectSession(item.id)}
                                className="flex min-w-0 flex-1 items-center gap-2 text-left text-[13px] font-medium outline-none disabled:opacity-50"
                                style={{
                                  color: isActive ? "var(--text)" : "var(--text)",
                                }}
                              >
                                <MessageSquare
                                  className="h-3.5 w-3.5 shrink-0"
                                  style={{ color: isActive ? "var(--brand)" : "var(--text-muted)" }}
                                />
                                <span className="truncate">{item.title}</span>
                              </button>

                              <div className="ml-1 flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
                                <button
                                  type="button"
                                  aria-label="重命名对话"
                                  disabled={disabled}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setEditingId(item.id);
                                    setDraftTitle(item.title);
                                  }}
                                  className="inline-flex h-6 w-6 items-center justify-center rounded-md hover:bg-[var(--surface-elevated)]"
                                  style={{ color: "var(--text-muted)" }}
                                >
                                  <Pencil className="h-3 w-3" />
                                </button>
                                <button
                                  type="button"
                                  aria-label="删除对话"
                                  disabled={disabled}
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onDeleteSession(item.id);
                                  }}
                                  className="inline-flex h-6 w-6 items-center justify-center rounded-md hover:bg-[var(--danger-soft)] hover:text-[var(--danger)]"
                                  style={{ color: "var(--text-muted)" }}
                                >
                                  <Trash2 className="h-3 w-3" />
                                </button>
                              </div>
                            </>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
          </div>
        )}
      </nav>

      <div className="shrink-0 space-y-1 border-t p-2.5" style={{ borderColor: "var(--border)" }}>
        {replayCount > 0 && (
          <button
            type="button"
            disabled={disabled}
            onClick={onOpenReplay}
            className="flex h-8 w-full items-center justify-between rounded-xl px-2.5 text-xs font-medium transition-colors hover:bg-[var(--sidebar-hover)] disabled:opacity-50"
            style={{ color: "var(--text-muted)" }}
          >
            <span className="inline-flex items-center gap-2">
              <History className="h-3.5 w-3.5" />
              <span>离线回放</span>
            </span>
            <span
              className="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
              style={{
                background: "var(--surface-elevated)",
                color: "var(--text-muted)",
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {replayCount}
            </span>
          </button>
        )}

        <button
          type="button"
          onClick={onToggleTheme}
          className="flex h-8 w-full items-center gap-2 rounded-xl px-2.5 text-xs font-medium transition-colors hover:bg-[var(--sidebar-hover)]"
          style={{ color: "var(--text-muted)" }}
        >
          {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          <span>{theme === "dark" ? "亮色模式" : "暗色模式"}</span>
        </button>

        {showLogout && onLogout && (
          <button
            type="button"
            disabled={disabled}
            onClick={onLogout}
            className="flex h-8 w-full items-center gap-2 rounded-xl px-2.5 text-xs font-medium transition-colors hover:bg-[var(--sidebar-hover)] disabled:opacity-50"
            style={{ color: "var(--text-muted)" }}
          >
            <LogOut className="h-3.5 w-3.5" />
            <span>退出访问</span>
          </button>
        )}
      </div>
    </div>
  );
}

export function Sidebar({
  open,
  onCollapse,
  ...rest
}: SidebarProps) {
  return (
    <>
      <motion.aside
        initial={false}
        animate={{ width: open ? 264 : 0, opacity: open ? 1 : 0 }}
        transition={{ duration: 0.2, ease: "easeOut" }}
        aria-hidden={!open}
        className="hidden h-full shrink-0 overflow-hidden md:block"
      >
        <SidebarContent onCollapse={onCollapse} {...rest} />
      </motion.aside>

      <AnimatePresence>
        {open && (
          <div className="fixed inset-0 z-40 flex md:hidden">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.16 }}
              onClick={onCollapse}
              className="fixed inset-0 bg-black/35 backdrop-blur-[1px]"
            />
            <motion.aside
              initial={{ x: -264 }}
              animate={{ x: 0 }}
              exit={{ x: -264 }}
              transition={{ duration: 0.2, ease: "easeOut" }}
              className="relative z-10 h-full"
            >
              <SidebarContent
                onCollapse={onCollapse}
                {...rest}
                onSelectSession={(id) => {
                  rest.onSelectSession(id);
                  onCollapse();
                }}
                onNewChat={() => {
                  rest.onNewChat();
                  onCollapse();
                }}
              />
            </motion.aside>
          </div>
        )}
      </AnimatePresence>
    </>
  );
}
