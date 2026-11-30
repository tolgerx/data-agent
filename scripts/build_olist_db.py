import argparse
import csv
import hashlib
import json
import sqlite3
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any


DEFAULT_MIRROR_BASE_URL = (
    "https://raw.githubusercontent.com/Ganesh7699/Brazilian-E-Commerce-OList/main/"
)
KAGGLE_CANONICAL_URL = "https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce"

CSV_SPECS: list[tuple[str, str, list[str]]] = [
    (
        "customers",
        "olist_customers_dataset.csv",
        [
            "customer_id",
            "customer_unique_id",
            "customer_zip_code_prefix",
            "customer_city",
            "customer_state",
        ],
    ),
    (
        "orders",
        "olist_orders_dataset.csv",
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
    ),
    (
        "products",
        "olist_products_dataset.csv",
        [
            "product_id",
            "product_category_name",
            "product_name_lenght",
            "product_description_lenght",
            "product_photos_qty",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
    ),
    (
        "product_category_name_translation",
        "product_category_name_translation.csv",
        ["product_category_name", "product_category_name_english"],
    ),
    (
        "order_items",
        "olist_order_items_dataset.csv",
        [
            "order_id",
            "order_item_id",
            "product_id",
            "seller_id",
            "shipping_limit_date",
            "price",
            "freight_value",
        ],
    ),
    (
        "order_payments",
        "olist_order_payments_dataset.csv",
        [
            "order_id",
            "payment_sequential",
            "payment_type",
            "payment_installments",
            "payment_value",
        ],
    ),
]

OLIST_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE customers (
    customer_id TEXT NOT NULL PRIMARY KEY,
    customer_unique_id TEXT NOT NULL,
    customer_zip_code_prefix TEXT NOT NULL,
    customer_city TEXT NOT NULL,
    customer_state TEXT NOT NULL
);

CREATE TABLE orders (
    order_id TEXT NOT NULL PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    order_status TEXT NOT NULL,
    order_purchase_timestamp TEXT NOT NULL,
    order_approved_at TEXT,
    order_delivered_carrier_date TEXT,
    order_delivered_customer_date TEXT,
    order_estimated_delivery_date TEXT NOT NULL
);

CREATE TABLE products (
    product_id TEXT NOT NULL PRIMARY KEY,
    product_category_name TEXT,
    product_name_lenght INTEGER,
    product_description_lenght INTEGER,
    product_photos_qty INTEGER,
    product_weight_g INTEGER,
    product_length_cm INTEGER,
    product_height_cm INTEGER,
    product_width_cm INTEGER
);

CREATE TABLE product_category_name_translation (
    product_category_name TEXT NOT NULL PRIMARY KEY,
    product_category_name_english TEXT NOT NULL
);

CREATE TABLE order_items (
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    order_item_id INTEGER NOT NULL,
    product_id TEXT NOT NULL REFERENCES products(product_id),
    seller_id TEXT NOT NULL,
    shipping_limit_date TEXT NOT NULL,
    price REAL NOT NULL,
    freight_value REAL NOT NULL,
    PRIMARY KEY (order_id, order_item_id)
);

CREATE TABLE order_payments (
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    payment_sequential INTEGER NOT NULL,
    payment_type TEXT NOT NULL,
    payment_installments INTEGER NOT NULL,
    payment_value REAL NOT NULL,
    PRIMARY KEY (order_id, payment_sequential)
);

CREATE INDEX idx_orders_status ON orders(order_status);
CREATE INDEX idx_orders_purchase_ts ON orders(order_purchase_timestamp);
CREATE INDEX idx_orders_customer_id ON orders(customer_id);
CREATE INDEX idx_order_items_order_id ON order_items(order_id);
CREATE INDEX idx_order_items_product_id ON order_items(product_id);
CREATE INDEX idx_order_payments_order_id ON order_payments(order_id);
CREATE INDEX idx_customers_unique_id ON customers(customer_unique_id);
CREATE INDEX idx_customers_state ON customers(customer_state);
CREATE INDEX idx_products_category ON products(product_category_name);
""".strip()


def _nullable_text(value: str) -> str | None:
    stripped = value.strip()
    return stripped if stripped else None


def _nullable_int(value: str) -> int | None:
    stripped = value.strip()
    if not stripped:
        return None
    numeric = float(stripped)
    if not numeric.is_integer():
        raise ValueError(f"预期为整数但收到：{value!r}")
    return int(numeric)


def _required_int(value: str) -> int:
    parsed = _nullable_int(value)
    if parsed is None:
        raise ValueError("必填整数字段为空")
    return parsed


def _required_float(value: str) -> float:
    stripped = value.strip()
    if not stripped:
        raise ValueError("必填浮点字段为空")
    return float(stripped)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_csv_files(raw_dir: Path, download: bool, base_url: str) -> dict[str, dict[str, Any]]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    files_meta: dict[str, dict[str, Any]] = {}
    base = base_url.rstrip("/") + "/"
    for _table, filename, _headers in CSV_SPECS:
        target = raw_dir / filename
        if not target.is_file():
            if not download:
                raise FileNotFoundError(
                    f"缺少原始文件：{target}。请先下载或添加 --download 参数。"
                )
            url = base + filename
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            target.write_bytes(data)
        files_meta[filename] = {
            "path": str(target),
            "size_bytes": target.stat().st_size,
            "sha256": _sha256(target),
        }
    return files_meta


def _load_table(
    connection: sqlite3.Connection,
    csv_path: Path,
    expected_headers: list[str],
    insert_sql: str,
    converter: Any,
) -> int:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != expected_headers:
            raise ValueError(
                f"{csv_path.name} 表头不匹配：期望 {expected_headers}，实际 {header}"
            )
        rows = [converter(row) for row in reader]
    connection.executemany(insert_sql, rows)
    return len(rows)


def build_olist_database(raw_dir: Path, db_path: Path) -> dict[str, Any]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    converters = {
        "customers": (
            "INSERT INTO customers VALUES (?, ?, ?, ?, ?)",
            lambda r: (
                r[0].strip(),
                r[1].strip(),
                r[2].strip(),
                r[3].strip(),
                r[4].strip(),
            ),
        ),
        "orders": (
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            lambda r: (
                r[0].strip(),
                r[1].strip(),
                r[2].strip(),
                r[3].strip(),
                _nullable_text(r[4]),
                _nullable_text(r[5]),
                _nullable_text(r[6]),
                r[7].strip(),
            ),
        ),
        "products": (
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            lambda r: (
                r[0].strip(),
                _nullable_text(r[1]),
                _nullable_int(r[2]),
                _nullable_int(r[3]),
                _nullable_int(r[4]),
                _nullable_int(r[5]),
                _nullable_int(r[6]),
                _nullable_int(r[7]),
                _nullable_int(r[8]),
            ),
        ),
        "product_category_name_translation": (
            "INSERT INTO product_category_name_translation VALUES (?, ?)",
            lambda r: (r[0].strip(), r[1].strip()),
        ),
        "order_items": (
            "INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?, ?)",
            lambda r: (
                r[0].strip(),
                _required_int(r[1]),
                r[2].strip(),
                r[3].strip(),
                r[4].strip(),
                _required_float(r[5]),
                _required_float(r[6]),
            ),
        ),
        "order_payments": (
            "INSERT INTO order_payments VALUES (?, ?, ?, ?, ?)",
            lambda r: (
                r[0].strip(),
                _required_int(r[1]),
                r[2].strip(),
                _required_int(r[3]),
                _required_float(r[4]),
            ),
        ),
    }

    row_counts: dict[str, int] = {}
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.executescript(OLIST_SCHEMA_SQL)
        for table, filename, headers in CSV_SPECS:
            sql, conv = converters[table]
            row_counts[table] = _load_table(
                connection, raw_dir / filename, headers, sql, conv
            )
        fk_violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise ValueError(f"外键校验失败：{fk_violations[:5]}")

        profile = profile_database(connection)
        profile["loaded_row_counts"] = row_counts
        return profile


def profile_database(connection: sqlite3.Connection) -> dict[str, Any]:
    def scalar(sql: str) -> Any:
        return connection.execute(sql).fetchone()[0]

    def pairs(sql: str) -> list[list[Any]]:
        return [list(r) for r in connection.execute(sql).fetchall()]

    tables = [table for table, _fn, _hd in CSV_SPECS]
    table_counts = {t: scalar(f"SELECT COUNT(*) FROM {t}") for t in tables}

    orphan_checks = {
        "orders_without_customer": scalar(
            "SELECT COUNT(*) FROM orders o LEFT JOIN customers c ON c.customer_id = o.customer_id WHERE c.customer_id IS NULL"
        ),
        "items_without_order": scalar(
            "SELECT COUNT(*) FROM order_items i LEFT JOIN orders o ON o.order_id = i.order_id WHERE o.order_id IS NULL"
        ),
        "items_without_product": scalar(
            "SELECT COUNT(*) FROM order_items i LEFT JOIN products p ON p.product_id = i.product_id WHERE p.product_id IS NULL"
        ),
        "payments_without_order": scalar(
            "SELECT COUNT(*) FROM order_payments p LEFT JOIN orders o ON o.order_id = p.order_id WHERE o.order_id IS NULL"
        ),
        "products_null_category": scalar(
            "SELECT COUNT(*) FROM products WHERE product_category_name IS NULL"
        ),
        "products_untranslated_nonnull_category": scalar(
            "SELECT COUNT(*) FROM products p LEFT JOIN product_category_name_translation t "
            "ON t.product_category_name = p.product_category_name "
            "WHERE p.product_category_name IS NOT NULL AND t.product_category_name IS NULL"
        ),
        "untranslated_category_names": pairs(
            "SELECT p.product_category_name, COUNT(*) FROM products p "
            "LEFT JOIN product_category_name_translation t ON t.product_category_name = p.product_category_name "
            "WHERE p.product_category_name IS NOT NULL AND t.product_category_name IS NULL "
            "GROUP BY p.product_category_name ORDER BY COUNT(*) DESC"
        ),
    }

    cardinality = {
        "orders_with_zero_items": scalar(
            "SELECT COUNT(*) FROM orders o WHERE NOT EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)"
        ),
        "delivered_orders_with_zero_items": scalar(
            "SELECT COUNT(*) FROM orders o WHERE o.order_status = 'delivered' "
            "AND NOT EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)"
        ),
        "orders_with_multi_items": scalar(
            "SELECT COUNT(*) FROM (SELECT order_id FROM order_items GROUP BY order_id HAVING COUNT(*) > 1)"
        ),
        "max_items_per_order": scalar(
            "SELECT MAX(c) FROM (SELECT COUNT(*) AS c FROM order_items GROUP BY order_id)"
        ),
        "orders_with_zero_payments": scalar(
            "SELECT COUNT(*) FROM orders o WHERE NOT EXISTS (SELECT 1 FROM order_payments p WHERE p.order_id = o.order_id)"
        ),
        "orders_with_multi_payments": scalar(
            "SELECT COUNT(*) FROM (SELECT order_id FROM order_payments GROUP BY order_id HAVING COUNT(*) > 1)"
        ),
        "max_payments_per_order": scalar(
            "SELECT MAX(c) FROM (SELECT COUNT(*) AS c FROM order_payments GROUP BY order_id)"
        ),
        "orders_with_both_multi_items_and_multi_payments": scalar(
            "SELECT COUNT(*) FROM ("
            "  SELECT i.order_id FROM "
            "    (SELECT order_id FROM order_items GROUP BY order_id HAVING COUNT(*) > 1) i "
            "  JOIN "
            "    (SELECT order_id FROM order_payments GROUP BY order_id HAVING COUNT(*) > 1) p "
            "  ON i.order_id = p.order_id"
            ")"
        ),
        "distinct_customer_id": scalar("SELECT COUNT(DISTINCT customer_id) FROM customers"),
        "distinct_customer_unique_id": scalar(
            "SELECT COUNT(DISTINCT customer_unique_id) FROM customers"
        ),
    }

    distributions = {
        "order_status": pairs(
            "SELECT order_status, COUNT(*) FROM orders GROUP BY order_status ORDER BY COUNT(*) DESC"
        ),
        "payment_type": pairs(
            "SELECT payment_type, COUNT(*) FROM order_payments GROUP BY payment_type ORDER BY COUNT(*) DESC"
        ),
        "top_10_customer_state": pairs(
            "SELECT customer_state, COUNT(*) FROM customers GROUP BY customer_state ORDER BY COUNT(*) DESC LIMIT 10"
        ),
        "purchase_timestamp_range": pairs(
            "SELECT MIN(order_purchase_timestamp), MAX(order_purchase_timestamp) FROM orders"
        )[0],
        "delivered_orders_missing_delivered_date": scalar(
            "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered' AND order_delivered_customer_date IS NULL"
        ),
    }

    baseline_metrics = {
        "delivered_orders": scalar(
            "SELECT COUNT(DISTINCT order_id) FROM orders WHERE order_status = 'delivered'"
        ),
        "merchandise_gmv": scalar(
            "SELECT ROUND(COALESCE(SUM(i.price), 0), 2) "
            "FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id "
            "WHERE o.order_status = 'delivered'"
        ),
        "average_order_value": scalar(
            "SELECT ROUND(COALESCE(SUM(i.price), 0) / NULLIF(COUNT(DISTINCT o.order_id), 0), 2) "
            "FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id "
            "WHERE o.order_status = 'delivered'"
        ),
        "delivered_payment_amount": scalar(
            "SELECT ROUND(COALESCE(SUM(p.payment_value), 0), 2) "
            "FROM orders o LEFT JOIN order_payments p ON p.order_id = o.order_id "
            "WHERE o.order_status = 'delivered'"
        ),
        "delivered_unique_customers": scalar(
            "SELECT COUNT(DISTINCT c.customer_unique_id) "
            "FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
            "WHERE o.order_status = 'delivered'"
        ),
    }

    return {
        "canonical_source": KAGGLE_CANONICAL_URL,
        "table_counts": table_counts,
        "orphan_checks": orphan_checks,
        "cardinality": cardinality,
        "distributions": distributions,
        "baseline_metrics": baseline_metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="构建并核验 Olist 6 表 SQLite 数据库")
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/olist"))
    parser.add_argument("--out", type=Path, default=Path("data/olist.sqlite"))
    parser.add_argument("--report", type=Path, default=Path("workspace/olist_profile.json"))
    parser.add_argument("--download", action="store_true", help="缺失 CSV 时从公开镜像下载")
    parser.add_argument("--base-url", default=DEFAULT_MIRROR_BASE_URL)
    args = parser.parse_args()

    files_meta = ensure_csv_files(args.raw_dir, args.download, args.base_url)
    profile = build_olist_database(args.raw_dir, args.out)
    profile["csv_files"] = files_meta
    profile["sqlite_path"] = str(args.out.resolve())

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(profile, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
