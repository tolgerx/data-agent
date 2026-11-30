import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from httpx import Client, MockTransport, Response
from openai import OpenAI

from src.dataagent.catalog import Catalog
from src.dataagent.demo import create_demo_database
from src.dataagent.eval import load_snapshot, main
from src.dataagent.eval_context import build_contexts
from src.dataagent.eval_results import equivalent


DEMO_CATALOG = Path(__file__).resolve().parents[1] / "configs" / "demo_catalog.json"


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.directory / "orders.sqlite"
        self.snapshot = self.directory / "first-pass.jsonl"
        create_demo_database(self.database)

    def test_abc_use_same_table_definitions_with_semantics_added_only_to_c(self):
        contexts = build_contexts(self.database, Catalog.load(DEMO_CATALOG))
        ddl = contexts["A"]["schema"]["tables"]
        metadata = contexts["B"]["schema"]["tables"]
        self.assertEqual(ddl.keys(), metadata.keys())
        self.assertEqual(contexts["B"]["schema"], contexts["C"]["schema"])
        self.assertNotIn("business_semantics", contexts["A"])
        self.assertNotIn("business_semantics", contexts["B"])
        self.assertEqual(contexts["C"]["business_semantics"]["metrics"][0]["name"], "已交付订单数")
        self.assertIn("PRIMARY KEY (order_id, item_no)", metadata["order_items"]["table_constraints"])
        foreign_key = metadata["order_items"]["columns"][0]["constraints"]
        self.assertIn("REFERENCES orders (order_id)", foreign_key)

    def test_cli_snapshot_and_scoring_keep_references_out_of_model_requests(self):
        questions = self.directory / "questions.jsonl"
        references = self.directory / "references.jsonl"
        report = self.directory / "report.json"
        questions.write_text(
            '{"id":"q1","question":"订单共几笔？","reference_sql":"gold_never_sent"}\n',
            encoding="utf-8",
        )
        references.write_text(
            '{"id":"q1","reference_sql":"SELECT COUNT(*) AS gold_never_sent FROM orders",'
            '"ordered":false}\n',
            encoding="utf-8",
        )
        requests = []
        answers = [
            '{"action":"sql","sql":"SELECT COUNT(*) + 1 FROM orders"}',
            'malformed',
            '```json\n{"action":"sql","sql":"SELECT COUNT(*) FROM orders"}\n```',
        ]

        def respond(request):
            requests.append(json.loads(request.content))
            return Response(200, json={
                "model": "mock-version",
                "choices": [{"message": {"role": "assistant", "content": answers[len(requests) - 1]}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            })

        client = OpenAI(
            base_url="https://model.example/v1",
            api_key="test-key",
            http_client=Client(transport=MockTransport(respond)),
        )
        common = [
            "--db", str(self.database), "--catalog", str(DEMO_CATALOG),
            "--snapshot", str(self.snapshot),
        ]
        with (
            patch.dict("os.environ", {
                "LLM_BASE_URL": "https://model.example/v1",
                "LLM_API_KEY": "test-key",
                "LLM_MODEL_NAME": "mock-request",
            }),
            patch("src.dataagent.eval.OpenAI", return_value=client),
            patch.object(sys, "argv", ["eval", "generate", *common, "--questions", str(questions)]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)

        manifest, attempts = load_snapshot(self.snapshot)
        self.assertEqual(manifest["temperature"], 0.0)
        self.assertEqual(len(requests), 3)
        for request in requests:
            self.assertEqual(request["temperature"], 0.0)
            self.assertNotIn("gold_never_sent", json.dumps(request))
            self.assertIsNone(json.loads(request["messages"][1]["content"])["previous_attempt"])
        self.assertEqual(attempts[1]["call"]["total_tokens"], 17)
        self.assertEqual(attempts[1]["call"]["raw_output"], "malformed")
        self.assertEqual(attempts[2]["draft"]["sql"], "SELECT COUNT(*) FROM orders")

        with (
            patch("src.dataagent.eval.OpenAI", side_effect=AssertionError("判分不应调用模型")),
            patch.object(sys, "argv", [
                "eval", "score", *common, "--references", str(references), "--report", str(report),
            ]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)
        summary = json.loads(report.read_text(encoding="utf-8"))["summary"]
        self.assertEqual(summary["A"]["outcomes"], {"wrong_result": 1})
        self.assertEqual(summary["A"]["sql_execution_rate"], 1.0)
        self.assertEqual(summary["B"]["outcomes"], {"model_error": 1})
        self.assertEqual(summary["C"]["execution_accuracy"], 1.0)

    def test_incomplete_snapshot_cannot_be_scored(self):
        self.snapshot.write_text('{"type":"manifest","version":1}\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "未完成"):
            load_snapshot(self.snapshot)


class ResultComparisonTests(unittest.TestCase):
    def compare(self, left, right, *, ordered=False, tolerance=0, truncated=False):
        return equivalent(
            {"columns": ["model_alias"], "rows": left, "truncated": truncated},
            {"columns": ["reference_alias"], "rows": right, "truncated": False},
            ordered=ordered,
            abs_tolerance=tolerance,
        )

    def test_order_duplicates_nulls_and_truncation(self):
        rows = [(None,), (1,), (1,)]
        self.assertTrue(self.compare(rows, [(1,), (None,), (1,)]))
        self.assertFalse(self.compare(rows, [(1,), (None,), (1,)], ordered=True))
        self.assertFalse(self.compare(rows, [(None,), (1,), (None,)]))
        self.assertFalse(self.compare(rows, rows, truncated=True))

    def test_numeric_tolerance_uses_one_to_one_row_matching(self):
        self.assertTrue(self.compare([(1,), (2,)], [(1,), (0,)], tolerance=1))
        self.assertFalse(self.compare([(1,), (1,)], [(1,), (3,)], tolerance=1))
        self.assertFalse(self.compare([(2**53 + 1,)], [(2**53,)], tolerance=1e-8))
