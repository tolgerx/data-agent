import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from httpx import Client, MockTransport, Response
from openai import OpenAI

from src.dataagent.catalog import Catalog
from src.dataagent.demo import DEMO_QUESTION, DEMO_SQL, create_demo_database, demo_draft
from src.dataagent.model import openai_generator
from src.dataagent.sqlite_query import QueryError, SQLiteQuery
from src.dataagent.workflow import build_query_graph


class QueryWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "orders.sqlite"
        create_demo_database(self.database)
        catalog = Path(__file__).resolve().parents[1] / "configs" / "demo_catalog.json"
        self.catalog = Catalog.load(catalog)
        self.executor = SQLiteQuery(self.database, self.catalog)

    def test_demo_counts_orders_and_excludes_freight_and_undelivered_orders(self):
        state = build_query_graph(self.catalog, self.executor, demo_draft).invoke(
            {"question": DEMO_QUESTION}
        )
        self.assertEqual(state["status"], "success")
        self.assertEqual(state["result"]["rows"], [(2, 41.0, 20.5)])

    def test_only_catalog_columns_can_be_read_and_writes_are_rejected(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TABLE internal_notes (note TEXT)")
            connection.execute("ALTER TABLE orders ADD COLUMN private_note TEXT")

        for sql in (
            "SELECT note FROM internal_notes",
            "SELECT COUNT(*) FROM internal_notes",
            "SELECT private_note FROM orders",
            "SELECT name FROM sqlite_schema",
            "SELECT 1",
            "WITH selected AS (SELECT order_id FROM orders) DELETE FROM orders",
            "SELECT order_id FROM orders; SELECT order_id FROM orders",
        ):
            with self.subTest(sql=sql), self.assertRaises(QueryError):
                self.executor.execute(sql)

        rows = self.executor.execute(
            "WITH all_orders AS (SELECT * FROM order_items) SELECT COUNT(*) FROM all_orders"
        )["rows"]
        self.assertEqual(rows, [(5,)])
        self.assertEqual(self.executor.execute("SELECT COUNT(*) FROM orders")["rows"], [(4,)])

    def test_model_adapter_passes_sqlite_feedback_into_repair(self):
        prompts = []

        def respond(request):
            self.assertEqual(request.url.path, "/v1/chat/completions")
            user_message = json.loads(request.content)["messages"][1]["content"]
            prompt = json.loads(user_message)
            prompts.append(prompt)
            sql = "SELECT missing_column FROM orders" if len(prompts) == 1 else DEMO_SQL
            return Response(200, json={"choices": [{"message": {
                "role": "assistant",
                "content": json.dumps({"action": "sql", "sql": sql}),
            }}]})

        with OpenAI(
            api_key="test-key",
            base_url="https://model.example/v1",
            http_client=Client(transport=MockTransport(respond)),
        ) as client:
            graph = build_query_graph(self.catalog, self.executor, openai_generator(client, "demo"))
            state = graph.invoke({"question": DEMO_QUESTION})

        self.assertEqual(state["status"], "success")
        self.assertEqual(state["result"]["rows"], [(2, 41.0, 20.5)])
        self.assertEqual(len(prompts), 2)
        self.assertIsNone(prompts[0]["previous_attempt"])
        self.assertIn("missing_column", prompts[1]["previous_attempt"]["error"])

    def test_executor_accepts_a_separate_query_deadline_for_evaluation(self):
        sql = (
            "SELECT COUNT(a.order_id) FROM orders a CROSS JOIN orders b CROSS JOIN orders c "
            "CROSS JOIN orders d CROSS JOIN orders e"
        )
        with (
            patch("src.dataagent.sqlite_query.monotonic", side_effect=[0.0] + [3.0] * 20),
            self.assertRaisesRegex(QueryError, "超时"),
        ):
            self.executor.execute(sql)

        evaluator = SQLiteQuery(self.database, self.catalog, timeout_seconds=10.0)
        with patch("src.dataagent.sqlite_query.monotonic", side_effect=[0.0] + [3.0] * 20):
            self.assertEqual(evaluator.execute(sql)["rows"], [(1024,)])

    def test_repair_stops_after_two_additional_attempts(self):
        def always_invalid(_question, _context, _previous):
            return {"action": "sql", "sql": "SELECT missing_column FROM orders"}

        graph = build_query_graph(self.catalog, self.executor, always_invalid)
        state = graph.invoke({"question": "有多少订单？"})
        self.assertEqual(state["status"], "failed")
        self.assertEqual(len(state["attempts"]), 3)

    def test_clarification_does_not_execute_sql(self):
        def needs_clarification(_question, _context, _previous):
            return {"action": "clarify", "message": "要查询哪个指标？"}

        graph = build_query_graph(self.catalog, self.executor, needs_clarification)
        state = graph.invoke({"question": "帮我看一下上个月。"})
        self.assertEqual(state["status"], "clarification")
        self.assertEqual(state["message"], "要查询哪个指标？")
        self.assertNotIn("result", state)
