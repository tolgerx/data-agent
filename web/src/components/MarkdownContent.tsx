import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { sanitizeBusinessProse } from "../utils/format";

export function MarkdownContent({ content }: { content: string }) {
  const displayContent = useMemo(() => sanitizeBusinessProse(content), [content]);

  return (
    <div className="prose-chat">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        disallowedElements={["img"]}
        components={{
          table({ children }) {
            return (
              <div className="my-3 overflow-x-auto rounded-xl border" style={{ borderColor: "var(--border)" }}>
                <table className="w-full text-left text-[13px]" style={{ fontVariantNumeric: "tabular-nums" }}>
                  {children}
                </table>
              </div>
            );
          },
          thead({ children }) {
            return <thead style={{ background: "var(--surface)" }}>{children}</thead>;
          },
          th({ children }) {
            return (
              <th className="border-b px-3 py-2 font-medium" style={{ borderColor: "var(--border)" }}>
                {children}
              </th>
            );
          },
          td({ children }) {
            return (
              <td className="border-t px-3 py-2" style={{ borderColor: "var(--border)" }}>
                {children}
              </td>
            );
          },
          code({ className, children, ...props }) {
            const isBlock = Boolean(className?.startsWith("language-"));
            if (isBlock) {
              return (
                <pre
                  className="scroller my-3 overflow-x-auto rounded-xl p-3.5 font-mono text-xs leading-relaxed code-surface"
                >
                  <code className={className} {...props}>
                    {children}
                  </code>
                </pre>
              );
            }
            return (
              <code
                className="rounded-md px-1.5 py-0.5 font-mono text-[0.84em]"
                style={{ background: "var(--surface-muted)" }}
                {...props}
              >
                {children}
              </code>
            );
          },
        }}
      >
        {displayContent}
      </ReactMarkdown>
    </div>
  );
}
