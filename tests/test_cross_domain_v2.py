import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.build_enterprise_v2_db import build_db
from scripts.eval_semantic_index_scaling import SAAS, cases, expanded_catalog, run
from src.dataagent.catalog import Catalog
from src.dataagent.semantic_index import SemanticIndex
from src.dataagent.semantic_diagnostics_v2 import diagnose_sql_v2


LINES = " JOIN invoice_lines il ON il.invoice_id=i.invoice_id"
PAYMENTS = " JOIN invoice_payments ip ON ip.invoice_id=i.invoice_id"
PAID = " WHERE i.invoice_status='paid'"
COUNT = "COUNT(DISTINCT i.invoice_id)"
DUP = "entity_key_duplication"
DROP = "inner_join_drops_optional_rows"
DIM = "incompatible_metric_dimension"


def query(expr, joins="", group=""):
    return f"SELECT {expr} FROM invoices i{joins}{PAID}{group}"


class CrossDomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        path = Path(folder.name) / "enterprise.sqlite"
        build_db(path)
        cls.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        cls.addClassCleanup(cls.db.close)
        cls.catalog = Catalog.load(SAAS)
        cls.inputs = list(cases(cls.catalog))

    def scalar(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def test_schema(self):
        self.assertEqual(self.db.execute("PRAGMA foreign_key_check").fetchall(), [])
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(len(tables), 20)
        self.assertEqual(tables, set(self.catalog.tables))
        edges = set()
        for name, meta in self.catalog.tables.items():
            columns = self.db.execute(f"PRAGMA table_info({name})").fetchall()
            self.assertEqual({r[1]: r[2] for r in columns},
                             {k: v.split("，")[0] for k, v in meta["columns"].items()})
            self.assertEqual([r[1] for r in sorted(columns, key=lambda r: r[5]) if r[5]],
                             meta["primary_key"])
            for row in self.db.execute(f"PRAGMA foreign_key_list({name})"):
                edges.add(frozenset([f"{name}.{row[3]}", f"{row[2]}.{row[4]}"]))
        self.assertEqual(edges, {frozenset(j["on"][0].split(" = ")) for j in self.catalog.joins})
        total = sum(self.scalar(f"SELECT COUNT(*) FROM {name}") for name in tables)
        self.assertTrue(1500 <= total <= 3000)

    def test_boundaries(self):
        self.assertGreater(self.scalar(query("COUNT(*)", " LEFT"+LINES) + " AND il.line_no IS NULL"), 0)
        self.assertGreater(self.scalar(query("COUNT(*)")), self.scalar(query(COUNT, LINES)))
        self.assertGreater(self.scalar(query("SUM(il.net_amount)", LINES+PAYMENTS)),
                           self.scalar(query("SUM(il.net_amount)", LINES)))
        self.assertGreater(self.scalar(query(COUNT)), self.scalar(query(
            "COUNT(DISTINCT a.org_unique_id)", " JOIN accounts a USING(account_billing_id)")))
        self.assertEqual({r[0] for r in self.db.execute("SELECT DISTINCT invoice_status FROM invoices")},
                         {"paid", "open", "void", "uncollectible"})

    def check_sql(self, question, sql, rule=None):
        rows = self.db.execute(sql).fetchall()
        self.assertTrue(rows)
        self.assertTrue(any(any(v is not None for v in row) for row in rows))
        report = diagnose_sql_v2(sql, self.catalog, question=question)
        if rule:
            self.assertEqual(report.status, "violation", report)
            self.assertIn(rule, {item["rule_id"] for item in report.findings}, report)
        else:
            self.assertEqual(report.status, "ok", report)
        return rows

    def test_references(self):
        self.assertEqual(len(self.inputs), 24)
        self.assertEqual(len({q["id"] for q, *_ in self.inputs}), 24)
        self.assertEqual(set.union(*(m for _, _, _, m in self.inputs)),
                         {m["name"] for m in self.catalog.metrics})
        for q, ref, _, _ in self.inputs:
            with self.subTest(case=q["id"]):
                self.check_sql(q["question"], ref["reference_sql"])

    def test_missing_filter(self):
        self.check_sql("已支付账单数", f"SELECT {COUNT} FROM invoices i", "required_filter_missing")

    def test_tax_mix(self):
        self.check_sql("净订阅收入", query("SUM(il.net_amount + il.tax_amount)", LINES),
                       "disallowed_measure_mix")

    def test_distinct_sum(self):
        self.check_sql("净订阅收入", query("SUM(DISTINCT il.net_amount)", LINES), DUP)

    def test_snapshot(self):
        self.check_sql("付费企业客户数", query("COUNT(DISTINCT a.account_billing_id)",
                       " JOIN accounts a ON a.account_billing_id=i.account_billing_id"), DUP)

    def test_fanout(self):
        self.check_sql("净订阅收入", query("SUM(il.net_amount)", LINES+PAYMENTS), DUP)

    def test_count_star(self):
        self.check_sql("已支付账单数", query("COUNT(*)", LINES), DUP)

    def test_inner_average(self):
        self.check_sql("账单均价", query("SUM(il.net_amount)*1.0/"+COUNT, " INNER"+LINES), DROP)

    def test_inner_count(self):
        self.check_sql("已支付账单数", query(COUNT, " INNER"+LINES), DROP)

    def test_channel(self):
        self.check_sql("按支付渠道统计净订阅收入", query("SUM(il.net_amount)", LINES+PAYMENTS,
                       " GROUP BY ip.payment_channel"), DIM)

    def test_product(self):
        joins = (LINES + PAYMENTS + " JOIN products_catalog pc ON pc.product_id=il.product_id"
                 " JOIN product_families pf ON pf.product_family_id=pc.product_family_id"
                 " JOIN business_units bu ON bu.bu_id=pf.bu_id")
        self.check_sql("按事业部统计已实收总额", query("SUM(ip.paid_amount)", joins,
                       " GROUP BY bu.bu_name"), DIM)

    def test_safe_inner_sum(self):
        self.check_sql("已支付税额总额", query("SUM(il.tax_amount)", " INNER"+LINES))

    def test_safe_detail_count(self):
        self.check_sql("已支付账单平均明细行数", query("COUNT(il.line_no)*1.0/"+COUNT, " LEFT"+LINES))

    def test_safe_ratio(self):
        ref = next(r for q, r, _, _ in self.inputs if q["id"] == "saas_019")
        result = self.check_sql("税费占比", ref["reference_sql"])[0][0]
        tax = self.scalar(query("SUM(il.tax_amount)", LINES))
        receipts = self.scalar(query("SUM(ip.paid_amount)", PAYMENTS))
        self.assertAlmostEqual(result, 100 * tax / receipts)

    def test_multihop_bridges(self):
        questions = {q["id"]: q["question"] for q, *_ in self.inputs}
        for catalog in (self.catalog, expanded_catalog()):
            index = SemanticIndex(catalog)
            for case, expected in [("saas_004", {"countries"}),
                                   ("saas_009", {"products_catalog", "product_families"})]:
                evidence = index.retrieve(questions[case])["evidence"]
                self.assertTrue(expected.issubset(evidence["bridge_tables"]), evidence)

    def test_scaling(self):
        rows = run()
        self.assertEqual([r["scale"] for r in rows], [6, 20, 50])
        self.assertEqual([r["questions"] for r in rows], [72, 24, 24])
        self.assertEqual([r["labeled"] for r in rows], [66, 24, 24])
        small, medium, large = [r["retention"] for r in rows]
        self.assertTrue(0 < large < medium < small <= 1)
        for row in rows:
            self.assertTrue(.8 <= row["tables"] <= 1)
            self.assertTrue(.8 <= row["metrics"] <= 1)
