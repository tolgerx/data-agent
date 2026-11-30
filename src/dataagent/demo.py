import sqlite3
from contextlib import closing
from pathlib import Path

from .catalog import CatalogContext
from .model import Attempt, Draft


DEMO_QUESTION = "已交付订单数、商品成交额和客单价分别是多少？"
DEMO_SQL = """
SELECT COUNT(DISTINCT o.order_id) AS delivered_orders,
       ROUND(COALESCE(SUM(i.price_cents), 0) / 100.0, 2) AS merchandise_amount,
       ROUND(COALESCE(SUM(i.price_cents), 0) / 100.0 / NULLIF(COUNT(DISTINCT o.order_id), 0), 2)
           AS average_order_value
FROM orders AS o
LEFT JOIN order_items AS i ON i.order_id = o.order_id
WHERE o.order_status = 'delivered'
""".strip()


def demo_draft(_question: str, _context: CatalogContext, _previous: Attempt | None) -> Draft:
    return {"action": "sql", "sql": DEMO_SQL}


def create_demo_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE orders (
                order_id TEXT NOT NULL PRIMARY KEY,
                order_status TEXT NOT NULL,
                purchased_at TEXT NOT NULL
            );
            CREATE TABLE order_items (
                order_id TEXT NOT NULL REFERENCES orders(order_id),
                item_no INTEGER NOT NULL,
                price_cents INTEGER NOT NULL,
                freight_cents INTEGER NOT NULL,
                PRIMARY KEY (order_id, item_no)
            );
            INSERT INTO orders VALUES
                ('o1', 'delivered', '2018-01-10'),
                ('o2', 'delivered', '2018-02-05'),
                ('o3', 'canceled', '2018-02-12'),
                ('o4', 'shipped', '2018-02-13');
            INSERT INTO order_items VALUES
                ('o1', 1, 1800, 350),
                ('o1', 2, 750, 220),
                ('o2', 1, 1550, 410),
                ('o3', 1, 6200, 800),
                ('o4', 1, 2100, 500);
        """)
