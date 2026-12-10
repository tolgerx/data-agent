import unittest
from pathlib import Path

from src.dataagent.catalog import Catalog
from src.dataagent.eval_inputs import load_cases
from src.dataagent.semantic_diagnostics import diagnose_sql


ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "experiments" / "pilot_v1"
DROP = "inner_join_drops_zero_item_orders"
FREIGHT = "freight_in_merchandise_metric"
DUPLICATION = "entity_key_duplication"
DELIVERED = "missing_delivered_filter"

# Exact drafts from pilot-first-pass.jsonl (SHA-256 2214060b08e06842a79e087e906c8062a783972818852ed215a3ea67ee47e30c).
# The archived snapshot is Git-ignored. Identical drafts share a fixture.
PILOT_FAILURES = [
    ("pilot_007", "AB", {DROP},
     "SELECT c.customer_state AS 州代码, COUNT(DISTINCT o.order_id) AS 已交付订单数, ROUND(SUM(oi.price), 2) AS 商品成交额 "
     "FROM orders o JOIN customers c ON o.customer_id = c.customer_id JOIN order_items oi ON o.order_id = oi.order_id "
     "WHERE o.order_status = 'delivered' GROUP BY c.customer_state ORDER BY 商品成交额 DESC LIMIT 5"),
    ("pilot_010", "A", {DROP},
     "SELECT COUNT(DISTINCT o.order_id) AS 已交付订单数, ROUND(SUM(oi.price), 2) AS 商品成交额, "
     "ROUND((SELECT SUM(op.payment_value) FROM order_payments op JOIN orders o2 ON op.order_id = o2.order_id "
     "WHERE o2.order_status = 'delivered'), 2) AS 实付总额 FROM orders o JOIN order_items oi ON o.order_id = oi.order_id "
     "WHERE o.order_status = 'delivered'"),
    ("pilot_010", "B", {DROP},
     "SELECT COUNT(DISTINCT o.order_id) AS 已交付订单数, ROUND(SUM(oi.price), 2) AS 商品成交额, "
     "ROUND((SELECT SUM(op.payment_value) FROM order_payments op JOIN orders o2 ON o2.order_id = op.order_id "
     "WHERE o2.order_status = 'delivered'), 2) AS 实付总额 FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
     "WHERE o.order_status = 'delivered'"),
    ("pilot_012", "A", {DROP},
     "SELECT strftime('%Y-%m', o.order_purchase_timestamp) AS month, COUNT(DISTINCT o.order_id) AS delivered_orders, "
     "ROUND(SUM(oi.price), 2) AS gmv, ROUND((SELECT SUM(op.payment_value) FROM order_payments op WHERE op.order_id IN "
     "(SELECT o2.order_id FROM orders o2 WHERE o2.order_status = 'delivered' AND strftime('%Y-%m', "
     "o2.order_purchase_timestamp) = strftime('%Y-%m', o.order_purchase_timestamp))), 2) AS total_paid "
     "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered' "
     "AND o.order_purchase_timestamp >= '2018-01-01' AND o.order_purchase_timestamp < '2018-04-01' "
     "GROUP BY strftime('%Y-%m', o.order_purchase_timestamp) ORDER BY month ASC"),
    ("pilot_013", "B", {DROP}, """WITH delivered_orders AS (
  SELECT o.order_id, c.customer_state
  FROM orders o
  JOIN customers c ON c.customer_id = o.customer_id
  WHERE o.order_status = 'delivered'
),
item_amount AS (
  SELECT d.customer_state, SUM(oi.price) AS gmv
  FROM delivered_orders d
  JOIN order_items oi ON oi.order_id = d.order_id
  GROUP BY d.customer_state
),
payment_amount AS (
  SELECT d.customer_state, SUM(p.payment_value) AS paid
  FROM delivered_orders d
  JOIN order_payments p ON p.order_id = d.order_id
  GROUP BY d.customer_state
)
SELECT i.customer_state AS state,
       ROUND(i.gmv, 2) AS gmv,
       ROUND(COALESCE(p.paid, 0), 2) AS paid,
       ROUND(COALESCE(p.paid, 0) - i.gmv, 2) AS diff
FROM item_amount i
LEFT JOIN payment_amount p ON p.customer_state = i.customer_state
ORDER BY diff DESC
LIMIT 5;"""),
    ("pilot_015", "AB", {DROP},
     "SELECT COUNT(DISTINCT o.order_id) AS 已交付订单数, ROUND(SUM(oi.price), 2) AS 商品成交额 "
     "FROM orders o JOIN order_items oi ON o.order_id = oi.order_id "
     "WHERE o.order_status = 'delivered' AND o.order_purchase_timestamp >= '2018-02-01' "
     "AND o.order_purchase_timestamp < '2018-03-01'"),
    ("pilot_016", "AB", {DROP, FREIGHT},
     "SELECT strftime('%Y-%m', o.order_purchase_timestamp) AS month, "
     "ROUND(SUM(oi.price + oi.freight_value) / COUNT(DISTINCT o.order_id), 2) AS avg_order_value "
     "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered' "
     "AND o.order_purchase_timestamp >= '2018-01-01' AND o.order_purchase_timestamp < '2018-07-01' "
     "GROUP BY strftime('%Y-%m', o.order_purchase_timestamp) ORDER BY month ASC"),
    ("pilot_021", "A", {DROP, FREIGHT},
     "SELECT COUNT(DISTINCT o.order_id) AS 已交付订单数, "
     "ROUND(SUM(oi.price + oi.freight_value) / COUNT(DISTINCT o.order_id), 2) AS 客单价, "
     "COUNT(DISTINCT c.customer_unique_id) AS 已交付下单客户数 FROM orders o "
     "JOIN customers c ON o.customer_id = c.customer_id JOIN order_items oi ON o.order_id = oi.order_id "
     "WHERE c.customer_state = 'RJ' AND o.order_status = 'delivered'"),
    ("pilot_021", "B", {DROP},
     "SELECT COUNT(DISTINCT o.order_id) AS 已交付订单数, "
     "ROUND(SUM(oi.price) / COUNT(DISTINCT o.order_id), 2) AS 客单价, "
     "COUNT(DISTINCT c.customer_unique_id) AS 已交付下单客户数 FROM orders o "
     "JOIN customers c ON o.customer_id = c.customer_id JOIN order_items oi ON o.order_id = oi.order_id "
     "WHERE c.customer_state = 'RJ' AND o.order_status = 'delivered'"),
]


class SemanticDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog.load(ROOT / "configs" / "olist_catalog.json")
        cls.questions = load_cases(PILOT / "questions.jsonl")

    def assert_rules(self, sql, expected, question=None):
        report = diagnose_sql(sql, self.catalog, question=question)
        self.assertEqual(report.status, "violation", report)
        self.assertTrue(expected <= {finding["rule_id"] for finding in report.findings}, report)
        self.assertIsNone(report.undecidable_reason)
        for finding in report.findings:
            self.assertTrue(finding["evidence"])
            self.assertTrue(finding["message"])

    def test_verified_reference_sql(self):
        references = [row for row in load_cases(PILOT / "references.jsonl").values() if row["reference_sql"]]
        self.assertEqual(len(references), 24)
        for row in references:
            identifier = row["id"]
            with self.subTest(identifier=identifier):
                report = diagnose_sql(row["reference_sql"], self.catalog, question=self.questions[identifier]["question"])
                self.assertEqual(report.status, "ok", report)

    def test_real_pilot_failures(self):
        self.assertEqual(sum(len(groups) for _, groups, _, _ in PILOT_FAILURES), 12)
        for identifier, groups, rules, sql in PILOT_FAILURES:
            for group in groups:
                with self.subTest(identifier=identifier, group=group):
                    self.assert_rules(sql, rules, self.questions[identifier]["question"])

    def test_status_filter_must_constrain_the_orders_source(self):
        for sql in (
            "SELECT COUNT(*) FROM orders",
            "SELECT COUNT(*) FROM orders o LEFT JOIN order_items i ON o.order_id = i.order_id "
            "AND o.order_status = 'delivered'",
            "SELECT COUNT(*) FROM orders o WHERE (o.order_status = 'delivered' AND o.order_id = 'a') "
            "OR o.order_id = 'b'",
            "SELECT COUNT(*) FROM orders o WHERE o.order_status IN ('delivered', 'shipped')",
            "SELECT COUNT(*) FROM orders WHERE order_status = 'shipped'",
        ):
            with self.subTest(sql=sql):
                self.assert_rules(sql, {DELIVERED}, "已交付订单数是多少？")

    def test_status_filter_on_aliases_and_through_ctes(self):
        for sql, question in (
            ("WITH d(id, status) AS (SELECT order_id, order_status FROM orders), "
             " renamed AS (SELECT id AS k, status AS s FROM d) "
             "SELECT COUNT(*) FROM renamed r WHERE r.s IN ('delivered')", "订单数"),
            ("SELECT COUNT(DISTINCT o.order_id) FROM orders o JOIN customers c "
             "ON c.customer_id = o.customer_id AND 'delivered' = o.order_status", "订单数"),
            ("SELECT COUNT(*) FROM orders o WHERE (o.order_status = 'delivered' AND o.order_id = 'a') "
             "OR (o.order_status = 'delivered' AND o.order_id = 'b')", "订单数"),
            ("SELECT COUNT(*) FROM orders WHERE order_status = 'canceled'", "已取消订单数"),
            ("SELECT COUNT(*) FROM orders WHERE order_status = 'delivered'; -- trailing comment", "订单数"),
            ("WITH unused AS (SELECT order_id FROM orders) "
             "SELECT COUNT(*) FROM orders WHERE order_status = 'delivered'", "订单数"),
        ):
            with self.subTest(sql=sql):
                self.assertEqual(diagnose_sql(sql, self.catalog, question=question).status, "ok")

    def test_amount_and_entity_rules(self):
        cases = (
            ("SELECT SUM(DISTINCT i.price) FROM orders o LEFT JOIN order_items i "
             "ON o.order_id = i.order_id WHERE o.order_status = 'delivered'", {DUPLICATION}, "商品成交额"),
            ("SELECT SUM(i.price), SUM(p.payment_value) FROM orders o JOIN order_items i "
             "ON o.order_id = i.order_id JOIN order_payments p ON p.order_id = o.order_id "
             "WHERE o.order_status = 'delivered'", {DUPLICATION}, "商品成交额和实付总额"),
            ("SELECT COUNT(DISTINCT c.customer_id) FROM orders o JOIN customers c ON c.customer_id = o.customer_id "
             "WHERE o.order_status = 'delivered'", {DUPLICATION}, "已交付下单客户数"),
            ("SELECT COUNT(DISTINCT o.customer_id) FROM orders o WHERE o.order_status = 'delivered'",
             {DUPLICATION}, "已交付下单客户数"),
            ("SELECT COUNT(*) FROM orders o JOIN order_items i ON o.order_id = i.order_id "
             "WHERE o.order_status = 'delivered'", {DUPLICATION, DROP}, None),
            ("SELECT COUNT(o.order_id) FROM orders o LEFT JOIN order_payments p ON p.order_id = o.order_id "
             "WHERE o.order_status = 'delivered'", {DUPLICATION}, "订单数"),
            ("WITH amounts AS (SELECT price + freight_value AS amount FROM order_items) "
             "SELECT AVG(a.amount) FROM amounts a", {FREIGHT}, "客单价"),
        )
        for sql, rules, question in cases:
            with self.subTest(sql=sql):
                self.assert_rules(sql, rules, question)

    def test_item_filter_and_preaggregation_preserve_intended_grain(self):
        for sql, question in (
            ("WITH items AS (SELECT order_id, SUM(price) AS price FROM order_items GROUP BY order_id) "
             "SELECT COUNT(*) FROM orders o LEFT JOIN items i ON i.order_id = o.order_id "
             "WHERE o.order_status = 'delivered'", "订单数"),
            ("WITH items AS (SELECT order_id FROM order_items WHERE price > 100) "
             "SELECT COUNT(DISTINCT o.order_id) FROM orders o JOIN items i ON i.order_id = o.order_id "
             "WHERE o.order_status = 'delivered'", "订单数"),
            ("SELECT COUNT(DISTINCT o.order_id) FROM orders o JOIN order_items i "
             "ON o.order_id = i.order_id AND i.product_id = 'shoe' WHERE o.order_status = 'delivered'", "订单数"),
            ("SELECT SUM(price + freight_value) FROM order_items", "商品价格和运费合计是多少？"),
            ("SELECT SUM(i.price) FROM orders o JOIN order_items i ON i.order_id = o.order_id "
             "WHERE o.order_status = 'delivered'", "全库已交付订单的商品成交额是多少？"),
            ("WITH delivered AS (SELECT o.order_id, c.customer_state AS state FROM orders o "
             "JOIN customers c ON o.customer_id = c.customer_id WHERE o.order_status = 'delivered'), "
             "items AS (SELECT d.state, SUM(i.price) AS gmv FROM delivered d "
             "JOIN order_items i ON i.order_id = d.order_id GROUP BY d.state), "
             "payments AS (SELECT d.state, SUM(p.payment_value) AS paid FROM delivered d "
             "JOIN order_payments p ON p.order_id = d.order_id GROUP BY d.state) "
             "SELECT SUM(i.gmv), SUM(p.paid) FROM payments p LEFT JOIN items i ON p.state = i.state",
             "商品成交额和实付总额"),
        ):
            with self.subTest(sql=sql):
                self.assertEqual(diagnose_sql(sql, self.catalog, question=question).status, "ok")

    def test_unsupported_sql_is_undecidable(self):
        for sql in (
            "SELECT COUNT(*) FROM orders UNION ALL SELECT 0",
            "WITH a AS (SELECT order_id FROM orders INTERSECT SELECT order_id FROM order_items) SELECT * FROM a",
            "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<3) SELECT x FROM n",
            "DELETE FROM orders",
            "SELECT * FROM orders; SELECT 1",
            "SELECT COUNT(*) FROM orders WHERE (",
            "SELECT FROM orders",
            "SELECT COUNT(*) FROM orders o WHERE EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)",
            "SELECT (SELECT SUM(i.price) FROM order_items i WHERE i.order_id = o.order_id) "
            "FROM orders o WHERE o.order_status = 'delivered'",
            "WITH a AS (SELECT order_status FROM orders LIMIT 10) "
            "SELECT COUNT(*) FROM a WHERE order_status = 'delivered'",
        ):
            with self.subTest(sql=sql):
                report = diagnose_sql(sql, self.catalog, question="订单数")
                self.assertEqual(report.status, "undecidable", report)
                self.assertFalse(report.findings)
                self.assertTrue(report.undecidable_reason)
