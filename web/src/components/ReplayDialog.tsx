import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import type { ReplayCaseMeta } from "../types";

const TYPE_LABELS: Record<string, string> = {
  single_step: "单步查询",
  clarify: "歧义澄清",
  unanswerable: "缺失数据",
  security: "安全拒绝",
  multi_step_comparison: "多维对比",
  multi_step_trend: "季度趋势",
  multi_step_yoy: "同比分析",
  multi_step_breakdown: "拆解汇总",
  multi_step_reconciliation: "口径对账",
};

interface ReplayDialogProps {
  open: boolean;
  cases: ReplayCaseMeta[];
  onClose: () => void;
  onSelectCase: (caseId: string) => void;
}

export function ReplayDialog({ open, cases, onClose, onSelectCase }: ReplayDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;

    const handleClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) {
        dialog.close();
      }
    };
    dialog.addEventListener("click", handleClick);
    return () => dialog.removeEventListener("click", handleClick);
  }, []);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="replay-dialog-title"
      // eslint-disable-next-line react/no-unknown-property
      closedby="any"
      onClose={onClose}
      className="replay-dialog m-auto w-full max-w-2xl rounded-2xl border p-0 shadow-2xl"
      style={{
        background: "var(--surface-elevated)",
        borderColor: "var(--border)",
        color: "var(--text)",
      }}
    >
      <div
        className="flex items-center justify-between border-b px-5 py-4"
        style={{ borderColor: "var(--border)" }}
      >
        <h2 id="replay-dialog-title" className="text-[15px] font-semibold">
          离线案例回放
        </h2>
        <button
          type="button"
          onClick={() => dialogRef.current?.close()}
          aria-label="关闭"
          className="inline-flex h-8 w-8 items-center justify-center rounded-full transition-opacity hover:opacity-75"
          style={{ color: "var(--text-muted)" }}
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="scroller max-h-[68vh] divide-y overflow-y-auto" style={{ borderColor: "var(--border)" }}>
        {cases.map((item) => (
          <button
            key={item.id}
            type="button"
            disabled={!item.has_trace}
            onClick={() => {
              onSelectCase(item.id);
              dialogRef.current?.close();
            }}
            className="flex w-full items-start gap-3 px-5 py-3.5 text-left transition-colors hover:opacity-80 disabled:opacity-40"
            style={{ borderColor: "var(--border)" }}
          >
            <span
              className="mt-0.5 shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-medium"
              style={{
                background: "var(--surface-muted)",
                color: "var(--text)",
              }}
            >
              {TYPE_LABELS[item.type] ?? item.type}
            </span>
            <span className="text-sm font-medium leading-relaxed">{item.question}</span>
          </button>
        ))}
      </div>
    </dialog>
  );
}
