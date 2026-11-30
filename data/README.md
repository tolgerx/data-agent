# 数据目录

原始数据文件（`data/raw/`）与生成的 SQLite 数据库（`data/*.sqlite`）默认不进入 Git。可用脚本从公开源或本地原始文件确定性重建并核验。

## 1. 数据来源与许可

- **规范来源**：[Brazilian E-Commerce Public Dataset by Olist (Kaggle)](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)
- **数据许可**：CC BY-NC-SA 4.0（仅用于学术研究与毕设实验）
- **本地获取方式**：`python -X utf8 scripts/build_olist_db.py --download`
  - 默认下载镜像：`https://raw.githubusercontent.com/Ganesh7699/Brazilian-E-Commerce-OList/main/`
  - 本次拉取与核验日期：`2026-12-01`
  - 本地数据库输出：`data/olist.sqlite`（已忽略）
  - 核验报告输出：`workspace/olist_profile.json`（已忽略）

## 2. 核心 6 张表与文件校验（SHA-256）

| 表名 | 原始 CSV | 行数 | 字节数 | SHA-256（前 16 位） | 主键 |
| --- | --- | ---: | ---: | --- | --- |
| `customers` | `olist_customers_dataset.csv` | 99,441 | 9,033,957 | `983a422239e1712d` | `(customer_id)` |
| `orders` | `olist_orders_dataset.csv` | 99,441 | 17,654,914 | `8df58ef3d2d7e994` | `(order_id)` |
| `products` | `olist_products_dataset.csv` | 32,951 | 2,379,446 | `3e6569628a17fbc7` | `(product_id)` |
| `product_category_name_translation` | `product_category_name_translation.csv` | 73 | 2,729 | `80b25e95fc4a0860` | `(product_category_name)` |
| `order_items` | `olist_order_items_dataset.csv` | 112,650 | 15,438,671 | `0bc4d068c4fe38cb` | `(order_id, order_item_id)` |
| `order_payments` | `olist_order_payments_dataset.csv` | 103,886 | 5,777,138 | `4f713964f2815dbb` | `(order_id, payment_sequential)` |

## 3. 关联基数与真实数据特征（实测核验）

- **引用完整性**：`orders.customer_id → customers`、`order_items.order_id → orders`、`order_items.product_id → products`、`order_payments.order_id → orders` 孤儿记录均为 **0**，`PRAGMA foreign_key_check` 通过。
- **1:N 订单明细扇出**：9,803 笔订单包含多条明细（单笔最多 21 条）；775 笔订单无任何商品明细（其中 `delivered` 订单缺明细数为 0，但在一般筛选或边界实例中仍须用 `LEFT JOIN` 防丢单）。
- **1:N 支付记录扇出**：2,961 笔订单包含多条支付流水（单笔最多 29 条）；1 笔订单无支付记录；**275 笔订单同时存在多条明细与多条支付流水**（若同层连接 `order_items` 与 `order_payments` 会触发双侧扇出翻倍）。
- **客户标识区分**：`customer_id` 为订单级客户标识（99,441 个），`customer_unique_id` 为自然人级去重客户标识（96,096 个）。
- **订单时间与空值特征**：
  - 下单时间 `order_purchase_timestamp` 范围：`2016-09-04 21:15:19` 至 `2018-10-17 17:30:18`。
  - `delivered` 状态共 96,478 笔，其中 **8 笔**缺失 `order_delivered_customer_date`（`NULL`）。
  - `products` 中 **610 条**商品缺失 `product_category_name`（`NULL`）；此外原表保留了 `product_name_lenght`、`product_description_lenght` 原始列名拼写。
- **州代码分布（Top 5）**：`SP`（41,746）、`RJ`（12,852）、`MG`（11,635）、`RS`（5,466）、`PR`（5,045）。

## 4. 受控边界实例数据库

- 构建脚本：`python -X utf8 scripts/build_boundary_db.py`
- 输出路径：`workspace/olist_boundary.sqlite`（已忽略，与 `data/olist.sqlite` 严格共享 6 表 DDL）
- 用途：专门包含“同价多明细（验证 `SUM(DISTINCT price)` 错误）”、“单笔多明细+多支付（验证双侧扇出）”、“零明细已交付订单（验证 `INNER JOIN` 丢单）”、“复购同一 `customer_unique_id`”和“跨月时间边界”的 5 笔可手算订单，用于离线复核 SQL 语义等价性，**结果与真实 Olist 集严格分开报告**。
