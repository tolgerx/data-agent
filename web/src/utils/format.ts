const COLUMN_LABEL_MAP: Record<string, string> = {
  gmv: "商品成交额",
  gmv_total: "商品成交额",
  total_gmv: "商品成交额",
  paid_total: "已交付实付总额",
  payment_total: "已交付实付总额",
  delivered_payment_total: "已交付实付总额",
  delivered_order_count: "已交付订单数",
  order_count: "订单数",
  orders_count: "订单数",
  aov: "客单价",
  avg_order_value: "客单价",
  diff: "差额",
  difference: "差额",
  gap: "差额",
  customer_state: "州",
  state: "州",
  quarter: "季度",
  order_quarter: "季度",
  month: "月份",
  order_month: "月份",
  year: "年份",
  order_year: "年份",
  product_category_name_english: "商品类目",
  product_category_name: "商品类目",
  category: "商品类目",
  freight_total: "运费总额",
  freight_value: "运费",
  share: "占比",
  ratio: "比例",
  pct: "占比 (%)",
  yoy: "同比增速",
  growth_rate: "增速",
  payment_type: "支付方式",
};

const MONETARY_KEYWORDS = [
  "gmv",
  "paid",
  "payment",
  "amount",
  "price",
  "freight",
  "aov",
  "diff",
  "gap",
  "revenue",
  "sales",
  "成交额",
  "实付",
  "客单价",
  "差额",
  "运费",
];

export function formatColumnLabel(col: string): string {
  const normalized = col.trim().toLowerCase();
  return COLUMN_LABEL_MAP[normalized] ?? col;
}

export function isMonetaryColumn(col?: string): boolean {
  if (!col) return false;
  const lower = col.toLowerCase();
  if (lower.includes("count") || lower.includes("qty") || lower.includes("rate") || lower.includes("pct")) {
    return false;
  }
  return MONETARY_KEYWORDS.some((kw) => lower.includes(kw));
}

export function formatCellValue(
  value: string | number | null,
  col?: string,
  withCurrency = false
): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "number") {
    const absFormatted = Number.isInteger(value)
      ? Math.abs(value).toLocaleString("en-US")
      : Math.abs(value).toLocaleString("en-US", {
          minimumFractionDigits: withCurrency && isMonetaryColumn(col) ? 2 : 0,
          maximumFractionDigits: 2,
        });
    const sign = value < 0 ? "-" : "";
    if (withCurrency && isMonetaryColumn(col)) {
      return `${sign}R$ ${absFormatted}`;
    }
    return `${sign}${absFormatted}`;
  }
  return String(value);
}
