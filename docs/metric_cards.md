# Olist 订单场景核心指标口径卡（v1）

本口径卡依据真实 Olist 数据字典与全库核验结果制定（先于评测问题集定稿）。所有实测基线均在 `data/olist.sqlite`（99,441 笔订单）与 `workspace/olist_boundary.sqlite`（5 笔手算边界订单）上核验通过。

---

## 指标 1：已交付订单数（`delivered_orders`）

- **业务别名**：已交付订单、订单数、订单量、成交订单数
- **实体键（Entity Key）**：`orders.order_id`
- **度量表（Measure Table）**：`orders`
- **必选过滤口径**：`orders.order_status = 'delivered'`
  - *注意*：全库中有 8 笔 `order_status = 'delivered'` 的订单缺少 `order_delivered_customer_date`（`NULL`），因此**不能**用 `order_delivered_customer_date IS NOT NULL` 替代状态过滤。
- **默认时间字段**：`orders.order_purchase_timestamp`（除非题干明确指明“按交付时间/签收时间”）
- **参考计算公式**：`COUNT(DISTINCT orders.order_id)`
- **关联与防扇出注意**：`orders` 到 `order_items` 与 `order_payments` 均为 `1:N`。一旦连接任何子表，必须按 `orders.order_id` 去重，禁止直接 `COUNT(*)`。
- **常见错误对照**：
  - `COUNT(*)` 接 `order_items`：行粒度膨胀为明细条数，多明细订单被重复计数。
  - 漏加 `orders.order_status = 'delivered'` 或将条件误放进 `LEFT JOIN ... ON`：混入 `canceled`/`shipped` 订单。
- **核验基线**：
  - 全量 `olist.sqlite`：**96,478**
  - 边界 `olist_boundary.sqlite`：**3**

---

## 指标 2：商品成交额（`merchandise_gmv`）

- **业务别名**：商品成交额、成交额、商品销售额、GMV
- **实体键（Entity Key）**：`(order_items.order_id, order_items.order_item_id)`
- **度量表（Measure Table）**：`order_items`
- **必选过滤口径**：`orders.order_status = 'delivered'`
- **默认时间字段**：`orders.order_purchase_timestamp`
- **参考计算公式**：`ROUND(COALESCE(SUM(order_items.price), 0), 2)`（单位：BRL 雷亚尔，**不含 `freight_value` 运费**）
- **关联与防扇出注意**：
  - 禁止使用 `SUM(DISTINCT order_items.price)`：同一订单的多件同价商品会被错误去重合并（在边界库中会把 `100 + 100` 错算成 `100`）。
  - 禁止将 `order_items` 与 `order_payments` 在同一 `SELECT` 层直接同时连接 `orders` 后求和：全库有 **275 笔**订单同时存在多明细与多支付，直接双侧 JOIN 会使 `SUM(order_items.price)` 被支付条数成倍放大。
  - 若需保留无明细订单语义，推荐以 `orders LEFT JOIN order_items` 并对汇总结果包裹 `COALESCE(..., 0)`。
- **常见歧义提示**：若用户只问“销售额/金额”且题干未明确是“商品金额（不含运费）”还是“用户实付总额（含运费/分期）”，在系统完整流程中属于可澄清口径；在评测集可回答题中以题干约定为准。
- **核验基线**：
  - 全量 `olist.sqlite`：**13,221,498.11**
  - 边界 `olist_boundary.sqlite`：**280.00**

---

## 指标 3：客单价（`average_order_value`）

- **业务别名**：客单价、平均订单金额、单均商品成交额
- **实体键（Entity Key）**：分子为 `(order_items.order_id, order_items.order_item_id)`，分母为 `orders.order_id`
- **度量表（Measure Table）**：`orders`（主集合）+ `order_items`（明细金额）
- **必选过滤口径**：`orders.order_status = 'delivered'`（分子与分母必须使用**完全一致的已交付订单集合**）
- **默认时间字段**：`orders.order_purchase_timestamp`
- **参考计算公式**：`ROUND(COALESCE(SUM(order_items.price), 0) / NULLIF(COUNT(DISTINCT orders.order_id), 0), 2)`
- **关联与防扇出注意**：
  - 必须使用 `orders LEFT JOIN order_items`，防止零明细的已交付订单被 `INNER JOIN` 丢弃从而虚高客单价（边界库 `b3` 即验证此坑：正确为 `280/3 = 93.33`，`INNER JOIN` 错算为 `280/2 = 140.00`）。
  - 禁止直接用 `AVG(order_items.price)`（那算的是“平均每件明细单价”，而非“每笔订单平均金额”）。
  - 分母为 0 时返回 `NULL`（用 `NULLIF(..., 0)` 防止除零）。
- **核验基线**：
  - 全量 `olist.sqlite`：**137.04**
  - 边界 `olist_boundary.sqlite`：**93.33**

---

## 指标 4：已交付实付总额（`delivered_payment_amount`）

- **业务别名**：实付总额、支付总额、实收金额、付款金额
- **实体键（Entity Key）**：`(order_payments.order_id, order_payments.payment_sequential)`
- **度量表（Measure Table）**：`order_payments`
- **必选过滤口径**：`orders.order_status = 'delivered'`
- **默认时间字段**：`orders.order_purchase_timestamp`
- **参考计算公式**：`ROUND(COALESCE(SUM(order_payments.payment_value), 0), 2)`（单位：BRL 雷亚尔，反映含运费与分期/券抵扣后的总支付流水）
- **关联与防扇出注意**：
  - 一笔订单可拆分为多条支付方式（如信用卡 + 代金券，全库共 2,961 笔多支付订单）。按支付方式分组时只统计该支付方式的 `payment_value`；汇总总实付时严禁同层连接 `order_items`（否则 `payment_value` 会按商品明细条数倍增）。
  - 若问题同时查询“商品成交额”和“实付总额”，必须用两个按 `order_id` 预聚合的 CTE 分别汇总后再关联 `orders`。
- **核验基线**：
  - 全量 `olist.sqlite`：**15,422,461.77**
  - 边界 `olist_boundary.sqlite`：**350.00**

---

## 指标 5：已交付下单客户数（`delivered_unique_customers`）

- **业务别名**：下单客户数、独立客户数、购买用户数、买家数
- **实体键（Entity Key）**：`customers.customer_unique_id`
- **度量表（Measure Table）**：`customers`
- **必选过滤口径**：`orders.order_status = 'delivered'`
- **默认时间字段**：`orders.order_purchase_timestamp`
- **参考计算公式**：`COUNT(DISTINCT customers.customer_unique_id)`
- **关联与防扇出注意**：
  - **关键业务陷阱**：Olist 中 `orders.customer_id`（`customers.customer_id`）是**订单级临时客户键**（99,441 个，与订单数一一对应），同一个自然人多次下单会生成不同的 `customer_id`，只有 `customers.customer_unique_id`（96,096 个）才是真正的唯一客户标识。
  - 若错写 `COUNT(DISTINCT orders.customer_id)`，在边界库中会把复购客户 `u1`（订单 `b1`、`b2`）重复计为 2 人（正确为 `2`，错误为 `3`）。
- **核验基线**：
  - 全量 `olist.sqlite`：**93,358**
  - 边界 `olist_boundary.sqlite`：**2**
