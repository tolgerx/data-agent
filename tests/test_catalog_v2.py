import hashlib
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.build_boundary_db import create_boundary_database
from src.dataagent.catalog import Catalog
from src.dataagent.semantic_index import SemanticIndex


ROOT = Path(__file__).resolve().parents[1]
V1 = ROOT / "configs/olist_catalog.json"
V2 = ROOT / "configs/olist_catalog_v2.json"
REAL = ROOT / "data/olist.sqlite"
BOUNDARY = ROOT / "workspace/olist_boundary.sqlite"

QUESTIONS = [
    "圣保罗本地客户数量是多少", "圣保罗州已交付订单数", "家居相关类目的商品成交额",
    "2018年第二季度已交付订单数", "第二季度已交付订单数", "按支付方式看商品成交额",
]

# b1/b2/b3: 2/2/0 lines, 200/80/0 merchandise, 25/15/0 freight,
# 225/95/30 paid. Only b1 has installments. u1 owns b1 and b2, u2 owns b3.
# All three are on time. Purchase-to-receipt minutes: 6670, 11155, 7320.
# Each entry is (boundary, real, FROM clause for scalar formulas).
ITEMS = "orders LEFT JOIN order_items USING(order_id)"
BUYERS = "orders JOIN customers USING(customer_id)"
BASELINES = {
    "已交付订单数": (3, 96478, "orders"),
    "商品成交额": (280.00, 13221498.11, ITEMS),
    "客单价": (93.33, 137.04, ITEMS),
    "已交付实付总额": (350.00, 15422461.77, "orders LEFT JOIN order_payments USING(order_id)"),
    "已交付下单客户数": (2, 93358, BUYERS),
    "平均履约时长": (5.82, 12.56, "orders"),
    "准时交付率": (100.00, 91.89, "orders"),
    "客户复购率": (50.00, 3.00, None),
    "已交付运费总额": (40.00, 2198275.64, ITEMS),
    "平台运费占比": (11.43, 14.25, None),
    "多件订单占比": (66.67, 9.99, None),
    "分期支付订单占比": (33.33, 51.47, None),
}


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


class CatalogContractTests(unittest.TestCase):
    def test_v1_snapshot(self):
        catalog = Catalog.load(V1)
        context = catalog.business_context()
        self.assertNotIn("dimensions", context)
        self.assertNotIn("metric_dimension_compatibility", context)
        # Captured before the v2 changes, including key order, evidence and context sizes.
        self.assertEqual(digest(context), "fec19fb73e7de4fc343db60a147f1507a6535d5bb668436a866933525d1910a5")
        index = SemanticIndex(catalog)
        self.assertEqual(
            digest([index.retrieve(q) for q in QUESTIONS]),
            "1b6b6f014ac88f61781694d8aa04fe63809cafc3fde781358f2ba9840f2546ca",
        )

    def test_v2_preserves_v1_definitions(self):
        old, new = Catalog.load(V1), Catalog.load(V2)
        self.assertEqual(new.version, "olist-v2")
        self.assertEqual(new.tables, old.tables)
        self.assertEqual(new.relationships, old.relationships)
        self.assertEqual([{k: v for k, v in j.items() if k != "optional_right"} for j in new.joins], old.joins)
        self.assertEqual({j["right"] for j in new.joins if j.get("optional_right")},
                         {"order_items", "product_category_name_translation"})
        self.assertEqual([m["name"] for m in new.metrics], list(BASELINES))
        for old_metric, metric in zip(old.metrics, new.metrics):
            self.assertEqual({k: metric[k] for k in old_metric}, old_metric)
        for metric in new.metrics:
            self.assertTrue({"measure_columns", "disallowed_mix_columns", "disallowed_distinct_keys",
                             "disallow_sum_distinct", "aggregation_semantics"} <= metric.keys())
        self.assertEqual(len(new.business_context()["dimensions"]), 5)
        self.assertEqual(len(new.business_context()["metric_dimension_compatibility"]), 4)

    def test_invalid_contracts(self):
        cases = [
            ("metrics.1.name", "已交付订单数"),
            ("metrics.0.entity_key", ["missing"]),
            ("metrics.0.entity_key", ["orders.missing"]),
            ("tables.orders.primary_key", ["customers.customer_id"]),
            ("tables.orders.grain", ["missing"]),
            ("joins.0.left", "missing"),
            ("joins.0.right", "missing"),
            ("joins.0.cardinality", "1:0"),
            ("metrics.0.aggregation_semantics", "unknown"),
            ("metrics.0.measure_columns", ["missing.order_id"]),
            ("metrics.0.measure_columns", ["orders.missing"]),
            ("metrics.0.measure_table", "missing"),
            ("metrics.0.disallowed_mix_columns", ["price"]),
            ("metrics.0.disallowed_distinct_keys", ["orders.missing"]),
            ("metrics.0.disallow_sum_distinct", 1),
            ("metrics.0.time_column", "orders.missing"),
            ("joins.1.optional_right", "true"),
            ("joins.1.left", "missing"),
            ("joins.1.right", "missing"),
            ("dimensions.0.hierarchy", ["customers.missing"]),
            ("dimensions.0.column", "missing"),
            ("dimensions.2.time_columns.0.column", "orders.missing"),
            ("dimensions.0.ambiguous_terms.0.term", " "),
            ("dimensions.0.ambiguous_terms.0.candidates", [1]),
            ("dimensions.0.ambiguous_terms.0.explicit_disambiguators", "州"),
            ("dimensions.0.ambiguous_terms.0.require_missing_year", 1),
            ("metric_dimension_compatibility.0.metrics", ["不存在"]),
            ("metric_dimension_compatibility.0.dimensions", ["不存在"]),
            ("metric_dimension_compatibility.0.compatible", 0),
        ]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "invalid.json"
            for key, value in cases:
                with self.subTest(key=key, value=value):
                    payload = json.loads(V2.read_text(encoding="utf-8"))
                    node = payload
                    *parts, last = key.split(".")
                    for part in parts:
                        node = node[int(part) if part.isdigit() else part]
                    node[last] = value
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        Catalog.load(path)


class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog.load(V2)
        cls.boundary = BOUNDARY
        if not cls.boundary.exists():
            tmp = TemporaryDirectory()
            cls.addClassCleanup(tmp.cleanup)
            cls.boundary = Path(tmp.name) / "boundary.sqlite"
            create_boundary_database(cls.boundary)

    def test_schema(self):
        for path in [self.boundary] + ([REAL] if REAL.is_file() else []):
            with readonly(path) as db:
                for name, table in self.catalog.tables.items():
                    with self.subTest(db=path.name, table=name):
                        columns = {r[1] for r in db.execute("SELECT * FROM pragma_table_info(?)", (name,))}
                        self.assertLessEqual(set(table["columns"]), columns)

    @unittest.skipUnless(REAL.is_file(), "本地未安装 Olist 真实库")
    def test_rollups(self):
        with readonly(REAL) as db:
            categories = {row[0] for row in db.execute("SELECT DISTINCT product_category_name FROM products")}
        rollups = next(d["rollups"] for d in self.catalog.dimensions if d["name"] == "商品类目")
        self.assertIn(len(rollups), range(6, 9))
        self.assertIn("家居生活", rollups)
        for name, members in rollups.items():
            with self.subTest(rollup=name):
                self.assertLessEqual(set(members), categories)

    def check_metrics(self, path, expected_index):
        with readonly(path) as db:
            # Keep repeated index lookups and temporary GROUP BY tables in memory.
            db.execute("PRAGMA cache_size = -131072")
            db.execute("PRAGMA temp_store = MEMORY")
            for metric in self.catalog.metrics:
                with self.subTest(metric=metric["name"]):
                    baseline = BASELINES[metric["name"]]
                    source = baseline[2]
                    sql = metric["formula"]
                    if source:
                        filters = " AND ".join(metric["required_filters"])
                        sql = f"SELECT {sql} FROM {source} WHERE {filters}"
                    self.assertEqual(db.execute(sql).fetchall(), [(baseline[expected_index],)])

    def test_boundary_metrics(self):
        self.check_metrics(self.boundary, 0)

    @unittest.skipUnless(REAL.is_file(), "本地未安装 Olist 真实库")
    def test_real_metrics(self):
        self.check_metrics(REAL, 1)


class RetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = SemanticIndex(Catalog.load(V2))

    def hints(self, question):
        return self.index.retrieve(question)["evidence"]["ambiguity_hints"]

    def test_geography(self):
        for term in ("圣保罗", "里约", "里约热内卢", QUESTIONS[0]):
            result = self.index.retrieve(term)["evidence"]
            self.assertEqual(len(result["ambiguity_hints"]), 1)
            self.assertIn("客户地理", result["ambiguity_hints"][0])
            self.assertFalse(any(hit["column"] == "customer_state" for hit in result["value_hits"]))
        for term in (QUESTIONS[1], "里约市", "里约热内卢州", "圣保罗市"):
            self.assertEqual(self.hints(term), [])
        self.assertEqual([h["canonical_value"] for h in self.index.retrieve("圣保罗市")["evidence"]["value_hits"]],
                         ["sao paulo"])

    def test_category_and_bridge(self):
        for q in (QUESTIONS[2], "电子相关", "时尚相关"):
            self.assertIn("商品类目", self.hints(q)[0])
        ctx = self.index.retrieve("按家居生活看已交付订单数")["context"]
        self.assertEqual([d["name"] for d in ctx["dimensions"]], ["商品类目"])
        self.assertTrue({"orders", "order_items", "products", "product_category_name_translation"} <= ctx["tables"].keys())
        self.assertNotIn("dimensions", self.index.retrieve("客户复购率")["context"])

    def test_column_names_and_dimension_only_questions(self):
        self.assertIn("不兼容", self.hints("商品成交额按payment_type分组")[0])
        result = self.index.retrieve("按product_category_name_english看订单数")
        self.assertEqual([d["name"] for d in result["context"]["dimensions"]], ["商品类目"])
        self.assertIn("order_items", result["evidence"]["bridge_tables"])
        for q in ("按支付方式统计", "按商品类目统计"):
            self.assertEqual(self.hints(q), [])

    def test_time(self):
        self.assertEqual(self.hints(QUESTIONS[3]), [])
        for term in (QUESTIONS[4], "q1", "Q2", "第三季度", "第四季度"):
            self.assertIn("缺少年份", self.hints(term)[0])
            self.assertEqual(self.hints("2018年" + term), [])
        for term in ("工作时间", "财年", "财季"):
            self.assertIn("订单时间", self.hints(term)[0])

    def test_compatibility(self):
        for rule in self.index.catalog.metric_dimension_compatibility:
            for name in rule["metrics"]:
                q = f"按{rule['dimensions'][0]}看{name}"
                with self.subTest(question=q):
                    result = self.index.retrieve(q)
                    self.assertEqual(result["context"]["metric_dimension_compatibility"], [rule])
                    hints = result["evidence"]["ambiguity_hints"]
                    self.assertEqual(len(hints), 1)
                    self.assertIn("不兼容", hints[0])
                    self.assertIn(rule["resolution"], hints[0])
        for q in ("按支付方式看已交付实付总额", "按商品类目看商品成交额"):
            self.assertEqual(self.hints(q), [])
            self.assertNotIn("metric_dimension_compatibility", self.index.retrieve(q)["context"])
