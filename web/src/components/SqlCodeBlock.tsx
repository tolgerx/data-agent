import { useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";

const SQL_KEYWORDS = new Set([
  "SELECT",
  "FROM",
  "JOIN",
  "LEFT",
  "RIGHT",
  "INNER",
  "OUTER",
  "CROSS",
  "WHERE",
  "GROUP",
  "BY",
  "ORDER",
  "HAVING",
  "WITH",
  "AS",
  "ON",
  "AND",
  "OR",
  "CASE",
  "WHEN",
  "THEN",
  "ELSE",
  "END",
  "LIMIT",
  "OFFSET",
  "DISTINCT",
  "IN",
  "BETWEEN",
  "IS",
  "NULL",
  "NOT",
  "DESC",
  "ASC",
  "UNION",
  "ALL",
  "EXISTS",
  "LIKE",
  "CAST",
  "OVER",
  "PARTITION",
]);

const SQL_FUNCTIONS = new Set([
  "COUNT",
  "SUM",
  "AVG",
  "MIN",
  "MAX",
  "ROUND",
  "COALESCE",
  "STRFTIME",
  "DATE",
  "DATETIME",
  "NULLIF",
  "IFNULL",
  "ABS",
  "LOWER",
  "UPPER",
  "SUBSTR",
  "LENGTH",
]);

const TOKEN_RE = /(--[^\n]*)|('(?:''|[^'])*')|(\b\d+(?:\.\d+)?\b)|(\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

interface SqlToken {
  text: string;
  className?: string;
}

function tokenizeSql(sql: string): SqlToken[] {
  const tokens: SqlToken[] = [];
  let lastIndex = 0;

  for (const match of sql.matchAll(TOKEN_RE)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      tokens.push({ text: sql.slice(lastIndex, idx) });
    }
    const [full, comment, str, num, word] = match;
    if (comment) {
      tokens.push({ text: full, className: "sql-comment" });
    } else if (str) {
      tokens.push({ text: full, className: "sql-str" });
    } else if (num) {
      tokens.push({ text: full, className: "sql-num" });
    } else if (word) {
      const upper = word.toUpperCase();
      if (SQL_KEYWORDS.has(upper)) {
        tokens.push({ text: full, className: "sql-kw" });
      } else if (SQL_FUNCTIONS.has(upper)) {
        tokens.push({ text: full, className: "sql-fn" });
      } else {
        tokens.push({ text: full });
      }
    }
    lastIndex = idx + full.length;
  }

  if (lastIndex < sql.length) {
    tokens.push({ text: sql.slice(lastIndex) });
  }
  return tokens;
}

interface SqlCodeBlockProps {
  sql: string;
  compact?: boolean;
}

export function SqlCodeBlock({ sql, compact = false }: SqlCodeBlockProps) {
  const [copied, setCopied] = useState(false);
  const tokens = useMemo(() => tokenizeSql(sql), [sql]);

  const copySql = async () => {
    await navigator.clipboard.writeText(sql);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="code-surface overflow-hidden rounded-xl">
      <div className="code-surface-header flex items-center justify-between px-3.5 py-2 text-[11px] font-medium">
        <span className="font-mono">SQLite · 只读</span>
        <button
          type="button"
          onClick={copySql}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-medium transition-opacity hover:opacity-85"
          style={{ color: "#d1d5db" }}
        >
          <AnimatePresence mode="wait" initial={false}>
            {copied ? (
              <motion.span
                key="copied"
                initial={{ opacity: 0, scale: 0.85 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.85 }}
                transition={{ duration: 0.12 }}
                className="inline-flex items-center gap-1"
                style={{ color: "#4ade80" }}
              >
                <Check className="h-3 w-3" />
                <span>已复制</span>
              </motion.span>
            ) : (
              <motion.span
                key="copy"
                initial={{ opacity: 0, scale: 0.85 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.85 }}
                transition={{ duration: 0.12 }}
                className="inline-flex items-center gap-1"
              >
                <Copy className="h-3 w-3" />
                <span>复制</span>
              </motion.span>
            )}
          </AnimatePresence>
        </button>
      </div>
      <pre
        className={`scroller overflow-x-auto font-mono text-xs leading-relaxed ${compact ? "p-3" : "p-4"}`}
      >
        <code>
          {tokens.map((tok, i) =>
            tok.className ? (
              <span key={i} className={tok.className}>
                {tok.text}
              </span>
            ) : (
              <span key={i}>{tok.text}</span>
            )
          )}
        </code>
      </pre>
    </div>
  );
}
