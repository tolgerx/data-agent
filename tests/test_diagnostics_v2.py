import re
import unittest
from pathlib import Path

from src.dataagent.catalog import Catalog
from src.dataagent.eval_inputs import load_cases
from src.dataagent.repair_guard_v2 import run_guarded_repair, select_effective_attempt
from src.dataagent.semantic_diagnostics_v2 import diagnose_sql_v2

if __package__:
    from .test_catalog_v2 import BASELINES
    from .test_semantic_diagnostics import PILOT_FAILURES
else:
    from test_catalog_v2 import BASELINES
    from test_semantic_diagnostics import PILOT_FAILURES

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "experiments/pilot_v1"
DUP = "entity_key_duplication"
DROP = "inner_join_drops_optional_rows"
DIM = "incompatible_metric_dimension"
MIX = "disallowed_measure_mix"
MISSING = "required_filter_missing"


def saas():
    def table(pk, **columns):
        return dict(description="", primary_key=pk, grain=pk, columns=columns)

    def metric(name, semantics, columns, **kwargs):
        return dict(name=name, aliases=[], definition="", aggregation_semantics=semantics,
                    required_filters=["accounts.state IN ('active')"], measure_columns=columns, **kwargs)

    return Catalog(
        version="saas", relationships=[],
        tables={
            "accounts": table(["uid"], uid="标识", state="状态", owner="持有人"),
            "invoice_lines": table(["acct", "seq"], acct="外键", seq="序号", net="净额", tax="税费"),
            "refunds": table(["rid"], rid="退款号", acct="外键", channel="渠道", method="方式", cash="退款"),
        },
        joins=[dict(left="accounts", right=t, on=[f"accounts.uid = {t}.acct"],
                    cardinality="1:N", optional_right=t == "invoice_lines")
               for t in ("invoice_lines", "refunds")],
        metrics=[
            metric("账户数", "parent_entity_count", ["accounts.uid"], entity_key=["accounts.uid"]),
            metric("持有人数", "distinct_entity_count", ["accounts.owner"], entity_key=["accounts.owner"],
                   disallowed_distinct_keys=["accounts.uid"]),
            metric("净收入", "additive_detail_sum", ["invoice_lines.net"],
                   disallow_sum_distinct=True, disallowed_mix_columns=["invoice_lines.tax"]),
            metric("退款额", "additive_detail_sum", ["refunds.cash"]),
        ],
        dimensions=[dict(name="渠道", table="refunds", column="channel", hierarchy=["refunds.method"])],
        metric_dimension_compatibility=[dict(metrics=["净收入"], dimensions=["渠道"], compatible=False,
                                             reason="无法归属", resolution="先确定主渠道")],
        value_mappings={"accounts.state": {"活跃": "active", "暂停": "paused"}},
    )


class ContractTests(unittest.TestCase):
    catalog = saas()
    join = " FROM accounts a JOIN invoice_lines l ON a.uid=l.acct"
    where = " WHERE a.state='active'"

    def check(self, sql, question=None, rule=None, status=None):
        report = diagnose_sql_v2(sql, self.catalog, question=question)
        self.assertEqual(report.status, status or ("violation" if rule else "ok"), report)
        if rule:
            self.assertIn(rule, {f["rule_id"] for f in report.findings}, report)
        return report

    def test_required(self):
        self.check("SELECT COUNT(*) FROM accounts", "账户数", MISSING)
        self.check("SELECT COUNT(*) FROM accounts WHERE state='paused'", "暂停账户数")
        self.check("SELECT COUNT(*) FROM accounts WHERE state='paused'", "活跃账户数", MISSING)
        self.check("SELECT SUM(net)" + self.join + " WHERE state='paused'", "暂停净收入", MISSING)

    def test_scope_filters(self):
        self.check("WITH x AS (SELECT state AS s FROM accounts) SELECT COUNT(*) FROM x WHERE s IN ('active')")
        self.check("SELECT SUM(net)" + self.join + " AND a.state='active'")
        self.check("SELECT SUM(net)" + self.join.replace("JOIN", "LEFT JOIN") + " AND a.state='active'", None, MISSING)
        self.check("SELECT COUNT(*) FROM accounts WHERE state='active' OR uid=1", None, MISSING)
        self.check("SELECT COUNT(*) FROM accounts WHERE state='active' OR (uid=1 AND state='active')")

    def test_conditional_sum_value_lineage(self):
        left = "COALESCE(SUM(CASE WHEN a.owner='x' THEN l.net END),0)"
        right = "SUM(CASE WHEN a.owner='y' THEN l.net ELSE 0 END)"
        source = self.join + self.where
        self.check(f"SELECT ({right}-{left})/NULLIF({left},0)" + source, "净收入")
        cte = f"WITH totals AS (SELECT {left} x, {right} y" + source + ") "
        self.check(cte + "SELECT (y-x)/NULLIF(x,0) FROM totals", "净收入")
        self.check("SELECT SUM(CASE WHEN l.seq>0 THEN a.uid ELSE l.net END)/SUM(l.net)" + source,
                   "净收入", DROP)
        self.check("WITH totals AS (SELECT SUM(l.net) x, COUNT(l.seq) n" + source + ") "
                   "SELECT x/n FROM totals", "净收入", DROP)

    def test_parent_key_plus_attribute(self):
        prefix = ("WITH x AS (SELECT l.acct AS k, SUBSTR(a.owner,1,1) initial, SUM(l.net) n"
                  + self.join + self.where + " GROUP BY l.acct, SUBSTR(a.owner,1,1)) ")
        query = ("SELECT SUM(x.n),SUM(r.cash) FROM accounts a LEFT JOIN x ON x.k=a.uid "
                 "LEFT JOIN refunds r ON r.acct=a.uid" + self.where)
        # Only the raw side is safe to sum when the other side has one row per parent.
        self.check(prefix + query.replace("SUM(x.n),", ""))
        self.check(prefix + query, None, DUP)
        both = (prefix.rstrip() + ", y AS (SELECT r.acct k, a.owner, SUM(r.cash) cash FROM accounts a "
                "JOIN refunds r ON a.uid=r.acct" + self.where + " GROUP BY r.acct,a.owner) ")
        self.check(both + query.replace("refunds r ON r.acct", "y r ON r.k"))
        self.check(prefix.replace("GROUP BY l.acct, ", "GROUP BY ") + query, None, DUP)

    def test_having_existence(self):
        for predicate in ("COUNT(l.acct)>0", "COUNT(l.acct)>=1", "COUNT(*)>0"):
            self.check("SELECT a.owner, SUM(l.net)" + self.join + self.where +
                       " GROUP BY a.owner HAVING " + predicate)
        self.check("SELECT a.owner, AVG(l.net)" + self.join + self.where +
                   " GROUP BY a.owner HAVING COUNT(l.acct)>0")
        self.check("SELECT COUNT(l.acct), SUM(l.net)" + self.join + self.where)
        for key in ("*", "a.uid"):
            self.check(f"SELECT COUNT({key})" + self.join + self.where, None, DUP)
        self.check("SELECT COUNT(a.uid)" + self.join + self.where +
                   " GROUP BY a.owner HAVING COUNT(a.uid)>0", "账户数", DUP)

    def test_scalar_only_cte_filters(self):
        sql = ("WITH h AS (SELECT a.owner kind, SUM(l.net) amt" + self.join +
               " {condition} GROUP BY a.owner), agg AS (SELECT "
               "COALESCE((SELECT amt FROM h WHERE kind='x'),0) x, "
               "COALESCE((SELECT amt FROM h WHERE kind='y'),0) y) "
               "SELECT (y-x)/NULLIF(x,0) FROM agg")
        self.check(sql.format(condition=""), "净收入", MISSING)
        self.check(sql.format(condition=self.where), "净收入")
        self.check("WITH unused AS (SELECT COUNT(*) FROM accounts) "
                   "SELECT COUNT(*) FROM accounts WHERE state='active'")

    def test_mix(self):
        self.check("SELECT SUM(net+tax) FROM invoice_lines", None, MIX)
        self.check("SELECT AVG(tax) FROM invoice_lines", "净收入", MIX)
        self.check("SELECT SUM(net+tax) FROM invoice_lines", "净收入含税费")
        self.check("SELECT SUM(net+tax) FROM invoice_lines", "净收入不含税费", MIX)

    def test_distinct(self):
        self.check("SELECT SUM(DISTINCT net) FROM invoice_lines", None, DUP)
        self.check("SELECT COUNT(DISTINCT uid) FROM accounts WHERE state='active'", "持有人数", DUP)

    def test_count_grain(self):
        for col in ("*", "a.uid"):
            self.check(f"SELECT COUNT({col})" + self.join + self.where, "账户数", DUP)
        self.check("SELECT COUNT(l.seq)" + self.join + self.where)
        self.check("SELECT a.uid" + self.join + self.where + " GROUP BY a.uid HAVING COUNT(l.seq)>=3", "账户数")

    def test_siblings(self):
        for agg in ("SUM(l.net)", "COUNT(l.seq)", "AVG(r.cash)"):
            self.check("SELECT " + agg + self.join + " JOIN refunds r ON r.acct=a.uid" + self.where, None, DUP)
        self.check("WITH x AS (SELECT acct,SUM(net) n FROM invoice_lines GROUP BY acct), "
                   "y AS (SELECT acct,SUM(cash) c FROM refunds GROUP BY acct) "
                   "SELECT SUM(n), SUM(c) FROM x JOIN y USING(acct)")

    def test_optional(self):
        self.check("SELECT SUM(l.net)" + self.join + self.where, "净收入")
        self.check("SELECT AVG(l.net)" + self.join + self.where, None, DROP)
        self.check("SELECT COUNT(DISTINCT a.uid)" + self.join + self.where, None, DROP)
        self.check("SELECT COUNT(DISTINCT a.uid)" + self.join + self.where + " AND l.net>0")
        self.check("SELECT COUNT(DISTINCT a.uid) FROM invoice_lines l LEFT JOIN accounts a ON l.acct=a.uid"
                   + self.where, None, DROP)

    def test_lookup_chain(self):
        catalog = saas()
        for child, parent, key in (("plans", "invoice_lines", "acct"), ("labels", "plans", "code")):
            catalog.tables[child] = dict(description="", columns={"code": "编码", "label": "名称"})
            catalog.joins.append(dict(left=parent, right=child, cardinality="N:1",
                                      on=[f"{parent}.{key} = {child}.code"]))
        sql = ("SELECT COUNT(DISTINCT a.uid)" + self.join +
               " JOIN plans p ON p.code=l.acct JOIN labels b ON b.code=p.code" + self.where)
        self.assertEqual(diagnose_sql_v2(sql, catalog).status, "violation")
        self.assertEqual(diagnose_sql_v2(sql + " AND b.label='annual'", catalog).status, "ok")

    def test_ratios(self):
        self.check("SELECT SUM(l.net)/NULLIF(SUM(l.net),0)" + self.join + self.where, "净收入")
        self.check("SELECT SUM(l.net)/COUNT(DISTINCT a.uid)" + self.join + self.where, None, DROP)

    def test_preaggregation_on_one_side(self):
        prefix = "WITH x AS (SELECT acct,SUM(net) n FROM invoice_lines GROUP BY acct) "
        self.check(prefix + "SELECT SUM(n) FROM x JOIN refunds USING(acct)", None, DUP)
        self.check(prefix + "SELECT SUM(cash) FROM x JOIN refunds USING(acct)")

    def test_dimensions(self):
        for col in ("channel", "method"):
            report = self.check(f"SELECT {col}, SUM(net) FROM invoice_lines JOIN refunds USING(acct) "
                                f"GROUP BY {col}", None, DIM)
            message = next(f["message"] for f in report.findings if f["rule_id"] == DIM)
            self.assertIn("无法归属", message)
            self.assertIn("先确定主渠道", message)
        self.check("WITH r AS (SELECT acct, MAX(channel) ch FROM refunds GROUP BY acct) "
                   "SELECT ch,SUM(net) FROM invoice_lines JOIN r USING(acct) GROUP BY ch")

    def test_undecidable(self):
        for sql in (
            "SELECT 1 UNION SELECT 2", "SELECT ROW_NUMBER() OVER () FROM accounts",
            "WITH RECURSIVE x AS (SELECT 1) SELECT * FROM x",
            "SELECT * FROM accounts RIGHT JOIN refunds ON uid=acct",
            "SELECT * FROM accounts WHERE uid IN (SELECT acct FROM refunds)",
            "SELECT (SELECT SUM(net) FROM invoice_lines WHERE acct=a.uid) FROM accounts a",
            "SELECT COUNT(*) FROM (SELECT state FROM accounts LIMIT 2) WHERE state='active'",
            "SELECT COUNT(*) FROM (SELECT MAX(state) s FROM accounts) WHERE s='active'",
        ):
            with self.subTest(sql=sql):
                self.check(sql, status="undecidable")


class OlistTests(unittest.TestCase):
    catalog = Catalog.load(ROOT / "configs/olist_catalog_v2.json")
    questions = load_cases(PILOT / "questions.jsonl")
    join = " FROM orders o JOIN order_items oi ON o.order_id=oi.order_id WHERE o.order_status='delivered'"

    def test_source(self):
        source = (ROOT / "src/dataagent/semantic_diagnostics_v2.py").read_text(encoding="utf-8")
        identifiers = set(self.catalog.tables)
        for table in self.catalog.tables.values():
            identifiers.update(table["columns"])
        for word in identifiers:
            self.assertNotRegex(source, re.compile(r"\b" + re.escape(word) + r"\b", re.I))
        for metric in self.catalog.metrics:
            self.assertNotIn(metric["name"], source)

    def test_pilot(self):
        refs = [r for r in load_cases(PILOT / "references.jsonl").values() if r["reference_sql"]]
        self.assertEqual(len(refs), 24)
        for r in refs:
            with self.subTest(key=r["id"]):
                report = diagnose_sql_v2(r["reference_sql"], self.catalog, question=self.questions[r["id"]]["question"])
                self.assertEqual(report.status, "ok", report)

    def test_failures(self):
        self.assertEqual(sum(len(groups) for _, groups, _, _ in PILOT_FAILURES), 12)
        for key, groups, _, sql in PILOT_FAILURES:
            for group in groups:
                with self.subTest(key=key, group=group):
                    report = diagnose_sql_v2(sql, self.catalog, question=self.questions[key]["question"])
                    self.assertEqual(report.status, "violation", report)

    def test_metrics(self):
        self.assertEqual(len(self.catalog.metrics), 12)
        for metric in self.catalog.metrics:
            name, sql = metric["name"], metric["formula"]
            if source := BASELINES[name][2]:
                sql = f"SELECT {sql} FROM {source} WHERE " + " AND ".join(metric["required_filters"])
            with self.subTest(name=name):
                report = diagnose_sql_v2(sql, self.catalog, question=name)
                self.assertEqual(report.status, "ok", report)

    def test_case_10(self):
        for col, label in (("price", "商品成交额"), ("freight_value", "运费总额")):
            report = diagnose_sql_v2(f"SELECT SUM(oi.{col})" + self.join, self.catalog, question="已交付订单的" + label)
            self.assertEqual(report.status, "ok", report)

    def test_non_null_contract(self):
        metric = next(m for m in self.catalog.metrics if m["name"] == "平均履约时长")
        sql = "SELECT " + metric["formula"] + " FROM orders WHERE order_status='delivered'"
        report = diagnose_sql_v2(sql, self.catalog, question=metric["name"])
        self.assertEqual([f["rule_id"] for f in report.findings], [MISSING])

    def test_half_year_comparison(self):
        base = (" FROM orders o JOIN order_items i USING(order_id) "
                "WHERE strftime('%Y',o.order_purchase_timestamp)='2017'")
        period = "strftime('%m',o.order_purchase_timestamp)<='06'"
        sql = (f"WITH h AS (SELECT {period} half, SUM(i.price) amt" + base +
               " GROUP BY half), agg AS (SELECT COALESCE((SELECT amt FROM h WHERE half=1),0) x, "
               "COALESCE((SELECT amt FROM h WHERE half=0),0) y) SELECT (y-x)/NULLIF(x,0) FROM agg")
        report = diagnose_sql_v2(sql, self.catalog, question="商品成交额变动率")
        self.assertIn(MISSING, {f["rule_id"] for f in report.findings})
        sql = (f"SELECT SUM(CASE WHEN {period} THEN i.price ELSE 0 END)/SUM(i.price)"
               + base + " AND o.order_status='delivered'")
        self.assertEqual(diagnose_sql_v2(sql, self.catalog, question="商品成交额占比").status, "ok")

    def test_detail(self):
        for sql in ("SELECT COUNT(oi.order_item_id)*1.0/COUNT(DISTINCT o.order_id)" + self.join,
                    "SELECT o.order_id" + self.join + " GROUP BY o.order_id HAVING COUNT(oi.order_item_id)>=3"):
            report = diagnose_sql_v2(sql, self.catalog, question="订单数")
            self.assertNotEqual(report.status, "undecidable")
            self.assertNotIn(DUP, {f["rule_id"] for f in report.findings})

    def test_incompatible(self):
        for measure, dim in (("oi.price", "op.payment_type"), ("op.payment_value", "p.product_category_name")):
            sql = (f"SELECT SUM({measure}) FROM order_items oi JOIN order_payments op USING(order_id) "
                   f"JOIN products p USING(product_id) GROUP BY {dim}")
            report = diagnose_sql_v2(sql, self.catalog)
            self.assertEqual(report.status, "violation")
            self.assertIn(DIM, {f["rule_id"] for f in report.findings})


class GuardTests(unittest.TestCase):
    def test_rollbacks(self):
        good = {"execution_status": "executed"}
        for status in ("model_error", "execution_error", "truncated", "clarification"):
            bad = {"execution_status": status}
            self.assertEqual(select_effective_attempt([good, bad]), (good, True, status))
            self.assertEqual(select_effective_attempt([bad]), (bad, False, None))

    def test_latest(self):
        first, last = (dict(execution_status="executed", value=i) for i in range(2))
        self.assertEqual(select_effective_attempt([first, last]), (last, False, None))
        self.assertIs(select_effective_attempt([first, last, dict(execution_status="model_error")])[0], last)

    def test_two_rounds(self):
        def attempt(status, error=None):
            return dict(execution_status=status, draft=dict(action="sql", sql="SELECT 1"),
                        execution_error=error, diagnostic=None)

        first = attempt("execution_error", "first")
        second = attempt("execution_error", "second")
        last = attempt("executed")
        replies = iter([second, last])
        histories = []

        def ask(history, instruction):
            histories.append(history)
            self.assertIsNone(instruction)
            return next(replies)

        result = run_guarded_repair(first, 2, ask, lambda reply, semantic: reply)
        self.assertEqual([len(h) for h in histories], [1, 2])
        self.assertEqual(result["attempts"], [first, second, last])
        self.assertIs(result["effective_attempt"], last)
        self.assertFalse(result["rollback_triggered"])
        self.assertIsNone(result["rollback_reason"])

    def test_audit(self):
        first = dict(execution_status="executed", draft=dict(action="sql", sql="SELECT 1"), execution_error=None,
                     diagnostic=dict(status="violation", findings=[dict(message="fix", evidence="1")]))
        bad = dict(execution_status="model_error", draft=None, diagnostic=None, execution_error=None)
        result = run_guarded_repair(first, 2, lambda history, _: history, lambda reply, semantic: bad)
        self.assertEqual(result["attempts"], [first, bad])
        self.assertIs(result["effective_attempt"], first)
        self.assertTrue(result["rollback_triggered"])
        self.assertEqual(result["rollback_reason"], "model_error")
        self.assertEqual(run_guarded_repair(first, 2, None, None, semantic=False)["attempts"], [first])
