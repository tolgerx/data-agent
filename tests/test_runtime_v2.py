import json
import os
import sqlite3
import sys
import unittest
from contextlib import chdir, closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from src.dataagent.__main__ import main
from src.dataagent.catalog import Catalog
from src.dataagent.model import ModelError
from src.dataagent.repair_guard_v2 import select_effective_attempt
from src.dataagent.runtime_v2 import DataAgentV2Orchestrator, is_v2_catalog, resolve_runtime_version
from src.dataagent.semantic_diagnostics_v2 import diagnose_sql_v2
from src.dataagent.semantic_index import SemanticIndex
from src.dataagent.server import create_app
from src.dataagent.sqlite_query import SQLiteQuery
from tests.test_agent import OLIST_CATALOG, create_agent_test_db


V2 = OLIST_CATALOG.with_name("olist_catalog_v2.json")
BAD = ("SELECT SUM(oi.price) FROM order_items oi JOIN order_payments op USING(order_id) "
       "GROUP BY op.payment_type")
FREIGHT = "SELECT SUM(freight_value) FROM order_items"


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.root / "fixture.sqlite"
        create_agent_test_db(self.db)
        self.catalog = Catalog.load(V2)
        self.executor = SQLiteQuery(self.db, self.catalog)

    def test_versions(self):
        legacy = Catalog.load(OLIST_CATALOG)
        self.assertEqual(resolve_runtime_version(legacy), "v1")
        self.assertEqual(resolve_runtime_version(self.catalog), "v2")
        self.assertEqual(resolve_runtime_version(self.catalog, "v1"), "v1")
        self.assertEqual(resolve_runtime_version(legacy, "v2"), "v2")
        for field in ("dimensions", "metric_dimension_compatibility", "version"):
            self.assertTrue(is_v2_catalog(replace(legacy, **{field: getattr(self.catalog, field)})))
        with self.assertRaises(ValueError):
            resolve_runtime_version(legacy, "v3")

    def test_optional_resolution(self):
        for rule in self.catalog.metric_dimension_compatibility:
            rule.pop("resolution", None)
        report = diagnose_sql_v2(BAD, self.catalog)
        finding = next(f for f in report.findings if f["rule_id"] == "incompatible_metric_dimension")
        self.assertIn(finding["message"], [rule["reason"] for rule in self.catalog.metric_dimension_compatibility])

    def test_guard(self):
        clean = {"execution_status": "executed", "diagnostic": {"status": "ok"}}
        flagged = {"execution_status": "executed", "diagnostic": {"status": "violation"}}
        clarify = {"execution_status": "clarification"}
        error = {"execution_status": "execution_error"}
        self.assertEqual(select_effective_attempt([clean, clarify], preserve_clarification=True),
                         (clarify, False, None))
        for prior, expected in [([clean, flagged], clean), ([flagged], flagged)]:
            self.assertEqual(select_effective_attempt([*prior, error], prefer_clean_diagnostic=True),
                             (expected, True, "execution_error"))

    def run_sql(self, *drafts):
        events = []
        agent = DataAgentV2Orchestrator(
            db_path=self.db, catalog=self.catalog, executor=self.executor,
            main_decider=Mock(side_effect=[{"action": "run_sql"}, {"action": "answer", "message": "完成"}]),
            sql_generator=Mock(side_effect=[
                {"action": "sql", "sql": draft} if isinstance(draft, str) else draft for draft in drafts
            ]), repairs=len(drafts) - 1,
        )
        trace = agent.run("查询金额", on_event=events.append)
        self.assertEqual([e["type"] for e in events], ["retrieval", "step", "subagent", "step", "done"])
        self.assertEqual(events[-1]["trace"], trace)
        self.assertEqual((trace["catalog_version"], trace["diagnostics_version"]), ("olist-v2", "v2"))
        run = trace["subagent_runs"][0]
        self.assertEqual(events[2]["subagent_run"], run)
        self.assertTrue(all("result" not in a for a in run["attempts"]))
        return run

    def test_diagnostics(self):
        run = self.run_sql(BAD)
        self.assertEqual(run["status"], "failed")
        self.assertIn("incompatible_metric_dimension", [f["rule_id"] for f in run["diagnostic"]["findings"]])
        run = self.run_sql(FREIGHT)
        self.assertEqual((run["status"], run["diagnostic"]["status"]), ("success", "ok"))
        self.assertEqual((run["rollback_triggered"], run["rollback_reason"]), (False, None))

    def test_rollback(self):
        for draft, reason in [(ModelError("offline"), "model_error"), ("SELECT missing FROM orders", "execution_error"),
                              ("SELECT order_id FROM orders", "truncated")]:
            with self.subTest(reason=reason):
                run = self.run_sql(BAD, draft)
                self.assertEqual((run["status"], run["rollback_triggered"], run["rollback_reason"]),
                                 ("success", True, reason))
                self.assertEqual(run["sql"], BAD)
                self.assertEqual(run["result"], self.executor.execute(BAD))
                self.assertEqual(run["diagnostic"], run["attempts"][0]["diagnostic"])
                self.assertEqual(run["diagnostic"]["status"], "violation")
                self.assertEqual(run["attempts"][1]["execution_status"], reason)

    def test_clarification(self):
        run = self.run_sql(BAD, {"action": "clarify", "message": "如何分摊？"})
        self.assertEqual((run["status"], run["message"]), ("clarification", "如何分摊？"))
        self.assertEqual((run["rollback_triggered"], run["rollback_reason"]), (False, None))
        self.assertIsNone(run["result"])
        self.assertIsNone(run["sql"])

    def test_search_limits_and_timeout(self):
        search_db = self.root / "search.sqlite"
        with closing(sqlite3.connect(search_db)) as db, db:
            db.execute("CREATE TABLE orders(order_id TEXT)")
            db.executemany("INSERT INTO orders(order_id) VALUES (?)",
                           [(f"hit-{i}",) for i in range(5)] + [(f"z-{i}",) for i in range(2000)])
        self.catalog.value_mappings["orders.order_id"] = {"never-match": "mapped"}
        index = SemanticIndex(self.catalog, search_db)
        with patch("src.dataagent.semantic_index.sqlite3.connect", wraps=sqlite3.connect) as connect:
            self.assertEqual(len(index.search_values("orders", "order_id", limit=500)), 50)
            self.assertIn("?mode=ro", connect.call_args.args[0])
        with patch("src.dataagent.semantic_index.monotonic", side_effect=[0, 3]):
            rows = index.search_values("orders", "order_id", "never-match")
        self.assertEqual([r["canonical_value"] for r in rows], ["mapped"])
        with patch("src.dataagent.semantic_index.monotonic", side_effect=[0, 3]):
            partial = index.search_values("orders", "order_id", "hit-", limit=50)
        self.assertTrue(0 < len(partial) <= 5)
        self.assertTrue(all("hit-" in row["canonical_value"] for row in partial))

    def test_serve_catalog_and_runtime(self):
        for env, catalog, runtime in [({}, V2, "auto"), ({"DATAAGENT_CATALOG_PATH": str(OLIST_CATALOG)},
                                                        OLIST_CATALOG, "v1")]:
            argv = ["dataagent", "serve", "--db", str(self.db)]
            if runtime != "auto":
                argv.extend(["--runtime-version", runtime])
            with (patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", argv),
                  patch("src.dataagent.server.create_app") as factory, patch("uvicorn.run")):
                self.assertEqual(main(), 0)
                self.assertEqual(factory.call_args.args[1].resolve(), catalog)
                self.assertEqual(factory.call_args.kwargs["runtime_version"], runtime)

    def test_agent_cli_auto_and_override(self):
        settings = {"LLM_BASE_URL": "https://example.invalid", "LLM_API_KEY": "fixture", "LLM_MODEL_NAME": "stub"}
        for runtime in ("auto", "v1"):
            argv = ["dataagent", "agent", "--db", str(self.db), "--catalog", str(V2),
                    "--question", "你好", "--runtime-version", runtime]
            with (patch.dict(os.environ, settings), patch.object(sys, "argv", argv),
                  patch("src.dataagent.__main__.OpenAI"), patch("builtins.print") as output,
                  chdir(self.root),
                  patch("src.dataagent.__main__.openai_agent_decider",
                        return_value=lambda _: {"action": "chat", "message": "你好"})):
                self.assertEqual(main(), 0)
                trace = json.loads(output.call_args.args[0])
                self.assertEqual(trace.get("diagnostics_version"), "v2" if runtime == "auto" else None)

    def test_web_default_runtime(self):
        with patch.dict(os.environ, {"LLM_API_KEY": "fixture", "LLM_BASE_URL": "https://example.invalid"}):
            app = create_app(self.db, catalog_path=V2, env_file=self.root / "empty",
                             runs_dir=self.root / "runs", sessions_dir=self.root / "sessions")
            with TestClient(app) as client:
                health = client.get("/api/health").json()
                self.assertEqual(health["catalog_version"], "olist-v2")
                self.assertEqual(health["runtime_version"], "v2")
                self.assertEqual(health["diagnostics_version"], "v2")
                self.assertEqual(len(client.get("/api/catalog").json()["metrics"]), 12)
                with patch("src.dataagent.server.openai_agent_decider",
                           return_value=lambda _: {"action": "chat", "message": "你好"}):
                    response = client.post("/api/chat/stream", json={"message": "你好"})
                events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
                self.assertEqual(events[-1]["type"], "done")
                self.assertEqual(events[-1]["trace"]["diagnostics_version"], "v2")
