import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from src.dataagent.catalog import Catalog
from src.dataagent.semantic_index import SemanticIndex


ROOT = Path(__file__).resolve().parents[1]
OLIST_CATALOG = ROOT / "configs" / "olist_catalog.json"


def create_sample_olist_db(db_path: Path) -> None:
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.executescript(
            """
            CREATE TABLE customers (
                customer_id TEXT PRIMARY KEY,
                customer_unique_id TEXT,
                customer_zip_code_prefix TEXT,
                customer_city TEXT,
                customer_state TEXT
            );
            CREATE TABLE orders (
                order_id TEXT PRIMARY KEY,
                customer_id TEXT REFERENCES customers (customer_id),
                order_status TEXT,
                order_purchase_timestamp TEXT,
                order_approved_at TEXT,
                order_delivered_carrier_date TEXT,
                order_delivered_customer_date TEXT,
                order_estimated_delivery_date TEXT
            );
            CREATE TABLE products (
                product_id TEXT PRIMARY KEY,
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
                product_category_name TEXT PRIMARY KEY,
                product_category_name_english TEXT
            );
            CREATE TABLE order_items (
                order_id TEXT REFERENCES orders (order_id),
                order_item_id INTEGER,
                product_id TEXT REFERENCES products (product_id),
                seller_id TEXT,
                shipping_limit_date TEXT,
                price REAL,
                freight_value REAL,
                PRIMARY KEY (order_id, order_item_id)
            );
            CREATE TABLE order_payments (
                order_id TEXT REFERENCES orders (order_id),
                payment_sequential INTEGER,
                payment_type TEXT,
                payment_installments INTEGER,
                payment_value REAL,
                PRIMARY KEY (order_id, payment_sequential)
            );
            INSERT INTO customers VALUES
                ('c1', 'u1', '01001', 'sao paulo', 'SP'),
                ('c2', 'u2', '20010', 'rio de janeiro', 'RJ');
            INSERT INTO orders VALUES
                ('o1', 'c1', 'delivered', '2017-10-05 10:00:00', NULL, NULL, '2017-10-12 10:00:00', NULL),
                ('o2', 'c2', 'canceled', '2017-10-06 10:00:00', NULL, NULL, NULL, NULL);
            INSERT INTO products VALUES ('p1', 'cama_mesa_banho', 10, 50, 1, 500, 20, 10, 15);
            INSERT INTO product_category_name_translation VALUES ('cama_mesa_banho', 'bed_bath_table');
            INSERT INTO order_items VALUES ('o1', 1, 'p1', 's1', '2017-10-08 00:00:00', 100.0, 20.0);
            INSERT INTO order_payments VALUES ('o1', 1, 'credit_card', 1, 120.0);
            """
        )


class SemanticIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.tmpdir / "olist.sqlite"
        create_sample_olist_db(self.db)
        self.catalog = Catalog.load(OLIST_CATALOG)
        self.index = SemanticIndex(self.catalog, self.db)

    def test_retrieves_metrics_values_and_prunes_context(self):
        result = self.index.retrieve("2017年圣保罗州家居床品的商品成交额是多少？")
        evidence = result["evidence"]
        metric_names = [item["name"] for item in evidence["matched_metrics"]]
        self.assertIn("商品成交额", metric_names)
        hits = {(h["table"], h["column"], h["canonical_value"]) for h in evidence["value_hits"]}
        self.assertIn(("customers", "customer_state", "SP"), hits)
        self.assertIn(("products", "product_category_name", "cama_mesa_banho"), hits)
        self.assertEqual(
            set(evidence["selected_tables"]),
            {"customers", "orders", "products", "order_items"},
        )
        self.assertLess(evidence["context_chars"], evidence["full_context_chars"])

    def test_bfs_join_closure_adds_bridge_tables(self):
        result = self.index.retrieve("各 product_category_name_english 的已交付订单数是多少？")
        evidence = result["evidence"]
        self.assertIn("product_category_name_translation", evidence["selected_tables"])
        self.assertIn("orders", evidence["selected_tables"])
        self.assertIn("order_items", evidence["bridge_tables"])
        self.assertIn("products", evidence["bridge_tables"])

    def test_ambiguity_hint_triggers_only_on_ambiguous_amount_terms(self):
        ambiguous = self.index.retrieve("2017年第四季度，圣保罗州的销售额是多少？")
        self.assertTrue(ambiguous["evidence"]["ambiguity_hints"])
        self.assertIn("商品成交额", ambiguous["evidence"]["ambiguity_hints"][0])
        self.assertIn("已交付实付总额", ambiguous["evidence"]["ambiguity_hints"][0])

        clear = self.index.retrieve("2017年第四季度，圣保罗州的商品成交额是多少？")
        self.assertEqual(clear["evidence"]["ambiguity_hints"], [])

    def test_search_values_combines_mappings_and_db_and_rejects_invalid_columns(self):
        hits = self.index.search_values("products", "product_category_name", "床品")
        self.assertEqual(hits[0]["canonical_value"], "cama_mesa_banho")
        self.assertEqual(hits[0]["source"], "value_mapping")

        db_hits = self.index.search_values("customers", "customer_state", "SP")
        self.assertTrue(any(item["canonical_value"] == "SP" for item in db_hits))

        with self.assertRaisesRegex(ValueError, "未知业务表"):
            self.index.search_values("internal_notes", "note", "")
        with self.assertRaisesRegex(ValueError, "不存在允许的字段"):
            self.index.search_values("orders", "secret_col", "")
