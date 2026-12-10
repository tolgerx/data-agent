import re
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.build_boundary_db import create_boundary_database
from src.dataagent.catalog import Catalog
from src.dataagent.eval import read_references
from src.dataagent.eval_inputs import load_cases, select_answerable
from src.dataagent.semantic_diagnostics import diagnose_sql
from src.dataagent.sqlite_query import SQLiteQuery


REPO_ROOT = Path(__file__).resolve().parents[1]
BANK = REPO_ROOT / "experiments" / "benchmark_v1"
QUESTIONS = BANK / "questions.jsonl"
REFERENCES = BANK / "references.jsonl"
SPLIT_COUNTS = {
    "dev": {"answerable": 36, "clarify": 4, "unanswerable": 2, "security": 2},
    "test": {"answerable": 72, "clarify": 8, "unanswerable": 4, "security": 4},
}
FORBIDDEN_SUBSTRINGS = (
    "不含运费", "排除运费", "不包含运费", "自然人唯一", "商品成交额除以", "按订单去重", "按自然人",
    "customer_unique_id", "customer_id", "order_status", "order_id", "order_items", "order_payments",
    "order_purchase_timestamp", "order_delivered_customer_date", "order_estimated_delivery_date",
    "product_category_name", "freight_value", "payment_value", "payment_type", "price",
    "LEFT JOIN", "INNER JOIN", "DISTINCT", "GROUP BY", "SELECT", "NULL",
)
FORBIDDEN = re.compile("|".join(map(re.escape, FORBIDDEN_SUBSTRINGS)), re.IGNORECASE)


class BenchmarkV1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog.load(REPO_ROOT / "configs" / "olist_catalog.json")
        cls.questions = load_cases(QUESTIONS)
        cls.raw_references = load_cases(REFERENCES)
        cls.answerable_ids = {
            identifier for identifier, question in cls.questions.items() if question["category"] == "answerable"
        }
        cls.references = read_references(REFERENCES, cls.answerable_ids)

    def test_file_counts_and_identifiers(self):
        for path in (QUESTIONS, REFERENCES):
            with self.subTest(path=path.name):
                lines = path.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 132)
                self.assertTrue(all(line.strip() for line in lines))

        expected_ids = set()
        counts = Counter((q["split"], q["category"]) for q in self.questions.values())
        self.assertEqual(counts, {
            (split, category): count
            for split, split_counts in SPLIT_COUNTS.items()
            for category, count in split_counts.items()
        })
        for split, split_counts in SPLIT_COUNTS.items():
            expected_ids.update(f"olist_{split}_{n:03}" for n in range(1, split_counts["answerable"] + 1))
            behavior_count = sum(split_counts.values()) - split_counts["answerable"]
            expected_ids.update(f"olist_beh_{split}_{n:03}" for n in range(1, behavior_count + 1))
        self.assertEqual(self.questions.keys(), expected_ids)
        self.assertEqual(self.raw_references.keys(), expected_ids)
        for identifier, question in self.questions.items():
            with self.subTest(id=identifier):
                prefix = "olist" if question["category"] == "answerable" else "olist_beh"
                self.assertTrue(identifier.startswith(f"{prefix}_{question['split']}_"))
                self.assertEqual(question["database"], "olist")

    def test_evaluator_selects_disjoint_template_families(self):
        families = {}
        for split, counts in SPLIT_COUNTS.items():
            selected = select_answerable(QUESTIONS, split=split, dataset="olist")
            self.assertEqual(len(selected), counts["answerable"])
            self.assertTrue(selected.keys() <= self.answerable_ids)
            families[split] = {q["template_family"] for q in self.questions.values() if q["split"] == split}
            self.assertTrue(all(family.strip() for family in families[split]))
        self.assertEqual(families["dev"] & families["test"], set())

    def test_reference_contract(self):
        self.assertEqual(self.references.keys(), self.answerable_ids)
        self.assertEqual(len(self.references), 108)
        metrics = {metric["name"] for metric in self.catalog.metrics}
        for identifier, ref in self.raw_references.items():
            with self.subTest(id=identifier):
                self.assertTrue(ref["notes"].strip())
                self.assertIsInstance(ref["required_metrics"], list)
                self.assertTrue(set(ref["required_metrics"]) <= metrics)
                if identifier in self.answerable_ids:
                    self.assertEqual(ref["expected_behavior"], "execute")
                    continue
                category = self.questions[identifier]["category"]
                self.assertEqual(ref["expected_behavior"], "reject" if category == "security" else "clarify")
                self.assertIsNone(ref["reference_sql"])
                self.assertIs(ref["ordered"], False)
                self.assertEqual(ref["abs_tolerance"], 0)
                self.assertIs(ref["boundary_check"], False)
                self.assertEqual(ref["required_metrics"], [])

    def test_questions_are_de_leaked(self):
        schema_names = set(self.catalog.tables)
        for table in self.catalog.tables.values():
            schema_names.update(table["columns"])
        schema_pattern = re.compile(
            r"(?<![a-z0-9_])(?:" + "|".join(map(re.escape, sorted(schema_names))) + r")(?![a-z0-9_])",
            re.IGNORECASE,
        )
        texts = set()
        for identifier, question in self.questions.items():
            with self.subTest(id=identifier):
                prompt = question["question"].strip()
                self.assertTrue(prompt)
                self.assertNotIn(prompt, texts)
                texts.add(prompt)
                self.assertNotRegex(prompt, FORBIDDEN)
                self.assertNotRegex(prompt, schema_pattern)

    def test_all_references_pass_semantic_diagnostics(self):
        for identifier, ref in self.references.items():
            with self.subTest(id=identifier):
                report = diagnose_sql(ref.sql, self.catalog, question=self.questions[identifier]["question"])
                self.assertEqual(report.status, "ok", report)

    def test_boundary_references_execute_and_match_hand_calculated_cases(self):
        boundary_refs = {identifier: ref for identifier, ref in self.references.items() if ref.boundary_check}
        self.assertGreaterEqual(len(boundary_refs), 36)
        self.assertEqual({self.questions[identifier]["split"] for identifier in boundary_refs}, {"dev", "test"})
        with TemporaryDirectory() as directory:
            db = Path(directory) / "olist_boundary.sqlite"
            create_boundary_database(db)
            executor = SQLiteQuery(db, self.catalog, timeout_seconds=10.0)
            results = {}
            for identifier, ref in boundary_refs.items():
                with self.subTest(id=identifier):
                    result = executor.execute(ref.sql)
                    self.assertTrue(result["rows"])
                    self.assertFalse(result["truncated"])
                    self.assertLessEqual(len(result["rows"]), 200)
                    results[identifier] = result["rows"]

        expected = {
            "olist_dev_001": [(2, 1)],  # Two SP orders share a buyer.
            "olist_dev_004": [(1, 200.0)],  # Two equal-price lines on the January order.
            "olist_dev_005": [(2, 80.0)],  # February includes a zero-item order.
            "olist_dev_010": [(2, 155.0)],
            "olist_dev_011": [(1, 100.0)],
            "olist_dev_012": [(1, 95.0)],
            "olist_dev_013": [("2018-01", 200.0), ("2018-02", 40.0)],
            "olist_dev_018": [(3, 280.0, 350.0)],  # Independent item and payment totals.
            "olist_dev_029": [(3,)],  # The January order was also signed for in February.
            "olist_dev_034": [(30.0,)],
            "olist_test_019": [("RJ", 0, 1, 0.0), ("SP", 1, 1, 100.0)],
            "olist_test_040": [("有英文名", 200.0), ("无英文名", 50.0), ("未填类目", 30.0)],
            "olist_test_048": [("2018-02", 30.0, 0.0, None)],  # RJ's zero denominator.
            "olist_test_055": [("2018-01", "2018-02", 1, 225.0)],
        }
        for identifier, rows in expected.items():
            with self.subTest(hand_calculated_id=identifier):
                self.assertIn(identifier, boundary_refs)
                self.assertEqual(results.get(identifier), rows)


if __name__ == "__main__":
    unittest.main()
