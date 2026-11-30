import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.build_boundary_db import EXPECTED_METRICS, create_boundary_database
from src.dataagent.catalog import Catalog
from src.dataagent.eval import read_references
from src.dataagent.eval_context import build_contexts
from src.dataagent.eval_inputs import load_cases, select_answerable
from src.dataagent.eval_results import equivalent
from src.dataagent.sqlite_query import SQLiteQuery


REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = REPO_ROOT / "configs" / "olist_catalog.json"
OLIST_DB_PATH = REPO_ROOT / "data" / "olist.sqlite"
PILOT_QUESTIONS = REPO_ROOT / "experiments" / "pilot_v1" / "questions.jsonl"
PILOT_REFERENCES = REPO_ROOT / "experiments" / "pilot_v1" / "references.jsonl"

REFERENCE_SQLS = {
    "delivered_orders": (
        "SELECT COUNT(DISTINCT o.order_id) AS delivered_orders "
        "FROM orders AS o WHERE o.order_status = 'delivered'"
    ),
    "merchandise_gmv": (
        "SELECT ROUND(COALESCE(SUM(i.price), 0), 2) AS merchandise_gmv "
        "FROM orders AS o LEFT JOIN order_items AS i ON i.order_id = o.order_id "
        "WHERE o.order_status = 'delivered'"
    ),
    "average_order_value": (
        "SELECT ROUND(COALESCE(SUM(i.price), 0) / NULLIF(COUNT(DISTINCT o.order_id), 0), 2) "
        "AS average_order_value "
        "FROM orders AS o LEFT JOIN order_items AS i ON i.order_id = o.order_id "
        "WHERE o.order_status = 'delivered'"
    ),
    "delivered_payment_amount": (
        "SELECT ROUND(COALESCE(SUM(p.payment_value), 0), 2) AS delivered_payment_amount "
        "FROM orders AS o LEFT JOIN order_payments AS p ON p.order_id = o.order_id "
        "WHERE o.order_status = 'delivered'"
    ),
    "delivered_unique_customers": (
        "SELECT COUNT(DISTINCT c.customer_unique_id) AS delivered_unique_customers "
        "FROM orders AS o JOIN customers AS c ON c.customer_id = o.customer_id "
        "WHERE o.order_status = 'delivered'"
    ),
}


class OlistAssetsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.boundary_db = Path(directory) / "olist_boundary.sqlite"
        create_boundary_database(self.boundary_db)
        self.catalog = Catalog.load(CATALOG_PATH)
        self.raw_catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        self.executor = SQLiteQuery(self.boundary_db, self.catalog)

    def _assert_schema_matches_db(self, db_path: Path) -> None:
        with closing(sqlite3.connect(db_path)) as conn:
            for table_name, table_spec in self.catalog.tables.items():
                cols = {
                    row[1]
                    for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
                }
                self.assertTrue(cols, f"数据库中缺少表：{table_name}")
                self.assertEqual(set(table_spec["columns"].keys()), cols)

    def test_olist_catalog_schema_matches_boundary_and_real_db(self):
        self.assertEqual(self.catalog.version, "olist-v1")
        self.assertEqual(len(self.catalog.metrics), 5)
        self._assert_schema_matches_db(self.boundary_db)

        if OLIST_DB_PATH.is_file():
            self._assert_schema_matches_db(OLIST_DB_PATH)
            with closing(sqlite3.connect(OLIST_DB_PATH)) as conn:
                for col_ref, mapping in self.raw_catalog["value_mappings"].items():
                    table, col = col_ref.split(".", 1)
                    db_values = {
                        row[0]
                        for row in conn.execute(f"SELECT DISTINCT {col} FROM {table}").fetchall()
                    }
                    for zh_label, code in mapping.items():
                        self.assertIn(
                            code,
                            db_values,
                            f"{col_ref} 的映射 {zh_label}->{code} 不存在于真实 Olist 库",
                        )

    def test_boundary_reference_metrics_match_hand_calculations(self):
        for metric_key, expected in EXPECTED_METRICS.items():
            with self.subTest(metric=metric_key):
                result = self.executor.execute(REFERENCE_SQLS[metric_key])
                self.assertEqual(result["rows"], [(expected,)])

    def test_boundary_catches_common_silent_semantic_bugs(self):
        buggy_cases = [
            (
                "delivered_orders_count_star_inner_join",
                "SELECT COUNT(*) FROM orders o JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["delivered_orders"],
            ),
            (
                "delivered_orders_count_star_left_join",
                "SELECT COUNT(*) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["delivered_orders"],
            ),
            (
                "delivered_orders_inner_join_drops_zero_item_order",
                "SELECT COUNT(DISTINCT o.order_id) FROM orders o JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["delivered_orders"],
            ),
            (
                "delivered_orders_left_join_on_filter_leak",
                "SELECT COUNT(DISTINCT o.order_id) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id AND o.order_status = 'delivered'",
                EXPECTED_METRICS["delivered_orders"],
            ),
            (
                "merchandise_gmv_sum_distinct_price",
                "SELECT ROUND(COALESCE(SUM(DISTINCT i.price), 0), 2) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["merchandise_gmv"],
            ),
            (
                "merchandise_gmv_dual_fanout",
                "SELECT ROUND(COALESCE(SUM(i.price), 0), 2) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id LEFT JOIN order_payments p ON p.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["merchandise_gmv"],
            ),
            (
                "merchandise_gmv_includes_freight",
                "SELECT ROUND(COALESCE(SUM(i.price + i.freight_value), 0), 2) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["merchandise_gmv"],
            ),
            (
                "merchandise_gmv_missing_status_filter",
                "SELECT ROUND(COALESCE(SUM(i.price), 0), 2) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id",
                EXPECTED_METRICS["merchandise_gmv"],
            ),
            (
                "aov_inner_join_drops_zero_item_order",
                "SELECT ROUND(COALESCE(SUM(i.price), 0) / NULLIF(COUNT(DISTINCT o.order_id), 0), 2) FROM orders o JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["average_order_value"],
            ),
            (
                "aov_avg_item_price",
                "SELECT ROUND(AVG(i.price), 2) FROM orders o JOIN order_items i ON i.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["average_order_value"],
            ),
            (
                "payment_amount_dual_fanout",
                "SELECT ROUND(COALESCE(SUM(p.payment_value), 0), 2) FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id LEFT JOIN order_payments p ON p.order_id = o.order_id WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["delivered_payment_amount"],
            ),
            (
                "unique_customers_wrong_customer_id",
                "SELECT COUNT(DISTINCT o.customer_id) FROM orders o WHERE o.order_status = 'delivered'",
                EXPECTED_METRICS["delivered_unique_customers"],
            ),
        ]
        for label, sql, true_value in buggy_cases:
            with self.subTest(bug=label):
                actual = self.executor.execute(sql)["rows"][0][0]
                self.assertNotEqual(
                    actual,
                    true_value,
                    f"边界实例未能区分错误 SQL ({label})：实际值与真值同为 {true_value}",
                )

    def test_eval_contexts_build_cleanly_for_olist_boundary_and_real_db(self):
        targets = [self.boundary_db]
        if OLIST_DB_PATH.is_file():
            targets.append(OLIST_DB_PATH)
        for db_path in targets:
            with self.subTest(db=db_path.name):
                contexts = build_contexts(db_path, self.catalog)
                self.assertEqual(set(contexts.keys()), {"A", "B", "C"})
                self.assertEqual(
                    set(contexts["A"]["schema"]["tables"].keys()),
                    set(self.catalog.tables.keys()),
                )
                self.assertEqual(
                    set(contexts["B"]["schema"]["tables"].keys()),
                    set(self.catalog.tables.keys()),
                )
                self.assertEqual(contexts["B"]["schema"], contexts["C"]["schema"])
                self.assertNotIn("business_semantics", contexts["A"])
                self.assertNotIn("business_semantics", contexts["B"])
                self.assertEqual(len(contexts["C"]["business_semantics"]["metrics"]), 5)

    def test_boundary_reference_scoring_with_eval_equivalent(self):
        for metric_key, expected in EXPECTED_METRICS.items():
            with self.subTest(metric=metric_key):
                actual = self.executor.execute(REFERENCE_SQLS[metric_key])
                ref = {"columns": [metric_key], "rows": [(expected,)], "truncated": False}
                wrong = {"columns": [metric_key], "rows": [(expected + 1,)], "truncated": False}
                self.assertTrue(equivalent(actual, ref, ordered=False, abs_tolerance=1e-8))
                self.assertFalse(equivalent(actual, wrong, ordered=False, abs_tolerance=1e-8))

    def test_pilot_v1_bank_passes_eval_loaders_and_executes_cleanly(self):
        all_questions = load_cases(PILOT_QUESTIONS)
        all_references = load_cases(PILOT_REFERENCES)
        self.assertEqual(set(all_questions.keys()), set(all_references.keys()))
        self.assertEqual(len(all_questions), 28)

        selected = select_answerable(PILOT_QUESTIONS, split="dev", dataset="olist")
        self.assertEqual(len(selected), 24)
        refs = read_references(PILOT_REFERENCES, selected.keys())
        self.assertEqual(len(refs), 24)

        for non_answerable_id in ("pilot_025", "pilot_026", "pilot_027", "pilot_028"):
            self.assertNotIn(non_answerable_id, selected)
            self.assertIn(non_answerable_id, all_references)
            self.assertIsNone(all_references[non_answerable_id]["reference_sql"])

        boundary_exec = SQLiteQuery(self.boundary_db, self.catalog, timeout_seconds=10.0)
        for qid, ref in refs.items():
            if ref.boundary_check:
                with self.subTest(db="boundary", id=qid):
                    res = boundary_exec.execute(ref.sql)
                    self.assertFalse(res["truncated"])
                    self.assertTrue(res["rows"], f"{qid} 在边界库返回空结果")

        if OLIST_DB_PATH.is_file():
            olist_exec = SQLiteQuery(OLIST_DB_PATH, self.catalog, timeout_seconds=10.0)
            for qid, ref in refs.items():
                with self.subTest(db="olist", id=qid):
                    res = olist_exec.execute(ref.sql)
                    self.assertFalse(res["truncated"])
                    self.assertTrue(res["rows"], f"{qid} 在 Olist 库返回空结果")
