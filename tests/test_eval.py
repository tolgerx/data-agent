import io
import json
import sqlite3
import sys
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from httpx import Client, MockTransport, Response
from openai import OpenAI

from src.dataagent.catalog import Catalog
from src.dataagent.demo import create_demo_database
from src.dataagent.eval import load_snapshot, main
from src.dataagent.eval_context import build_contexts
from src.dataagent.eval_inputs import select_answerable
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

    def test_contract_filters_to_dev_and_reports_boundary_checks_separately(self):
        catalog_path = self.directory / "catalog.json"
        catalog = json.loads(DEMO_CATALOG.read_text(encoding="utf-8"))
        catalog["joins"] = [{
            "left": "orders", "right": "order_items",
            "on": ["orders.order_id = order_items.order_id"], "cardinality": "1:N",
        }]
        catalog["value_mappings"] = {"orders.order_status": {"已交付": "delivered"}}
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        questions = self.directory / "questions.jsonl"
        question_rows = [
            {"id": "dev", "split": "dev", "database": "olist", "tags": ["metric:orders"],
             "template_family": "count_orders", "question": "订单有几笔？"},
            {"id": "test", "split": "test", "database": "olist",
             "template_family": "order_values", "question": "商品订单金额是多少？"},
            {"id": "clarify", "split": "dev", "database": "olist",
             "category": "clarify", "question": "帮我看看业绩。"},
        ]
        questions.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in question_rows),
            encoding="utf-8",
        )
        references = self.directory / "references.jsonl"
        references.write_text(
            '{"id":"dev","expected_behavior":"execute","reference_sql":"SELECT COUNT(*) '
            'AS hidden_gold FROM orders","ordered":false,"abs_tolerance":0,"boundary_check":true}\n'
            '{"id":"clarify","expected_behavior":"clarify","reference_sql":null}\n',
            encoding="utf-8",
        )
        boundary = self.directory / "boundary.sqlite"
        create_demo_database(boundary)
        with closing(sqlite3.connect(boundary)) as connection, connection:
            connection.execute("INSERT INTO orders VALUES ('boundary', 'delivered', '2018-01-01')")
        prompts = []

        def respond(request):
            body = json.loads(request.content)
            self.assertEqual(body["thinking"], {"type": "disabled"})
            prompt = json.loads(body["messages"][1]["content"])
            prompts.append(prompt)
            return Response(200, json={"choices": [{"message": {
                "role": "assistant",
                "content": json.dumps({
                    "action": "sql",
                    "sql": "SELECT COUNT(*) FROM orders WHERE order_id <> 'boundary'",
                }),
            }}]})

        client = OpenAI(
            base_url="https://model.example/v1",
            api_key="test-key",
            http_client=Client(transport=MockTransport(respond)),
        )
        common = [
            "--db", str(self.database), "--catalog", str(catalog_path),
            "--snapshot", str(self.snapshot),
        ]
        with (
            patch.dict("os.environ", {
                "LLM_BASE_URL": "https://model.example/v1",
                "LLM_API_KEY": "test-key",
                "LLM_MODEL_NAME": "mock",
            }),
            patch("src.dataagent.eval.OpenAI", return_value=client),
            patch.object(sys, "argv", [
                "eval", "generate", *common, "--questions", str(questions),
                "--split", "dev", "--dataset", "olist", "--disable-thinking",
            ]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)
        manifest, attempts = load_snapshot(self.snapshot)
        self.assertEqual(list(manifest["questions"]), ["dev"])
        self.assertEqual(len(attempts), 3)
        self.assertEqual(manifest["thinking"], "disabled")
        self.assertTrue(all(prompt["question"] == "订单有几笔？" for prompt in prompts))
        self.assertEqual(manifest["question_tags"], {"dev": ["metric:orders"]})
        self.assertNotIn("value_mappings", prompts[1]["catalog"])
        c_semantics = prompts[2]["catalog"]["business_semantics"]
        self.assertEqual(c_semantics["value_mappings"], catalog["value_mappings"])
        self.assertEqual(c_semantics["joins"], catalog["joins"])

        report = self.directory / "report.json"
        with (
            patch("src.dataagent.eval.OpenAI", side_effect=AssertionError("判分不应调用模型")),
            patch.object(sys, "argv", [
                "eval", "score", *common, "--references", str(references),
                "--boundary-db", str(boundary), "--query-timeout", "5", "--report", str(report),
            ]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)
        scored = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(scored["query_timeout_seconds"], 5)
        self.assertEqual(scored["summary"]["C"]["execution_accuracy"], 1.0)
        self.assertEqual(scored["summary"]["C"]["boundary_outcomes"], {"wrong_result": 1})
        self.assertEqual(scored["boundary_reference_results"]["dev"]["rows"], [[5]])

    def test_same_template_family_cannot_cross_splits(self):
        questions = self.directory / "questions.jsonl"
        questions.write_text(
            '{"id":"q1","split":"dev","template_family":"same","question":"example"}\n'
            '{"id":"q2","split":"test","template_family":"same","question":"example"}\n',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "同时出现在"):
            select_answerable(questions, "dev", None)

    def test_reasoning_effort_and_request_timeout_and_mutual_exclusion(self):
        questions = self.directory / "questions.jsonl"
        questions.write_text(
            '{"id":"q1","split":"dev","database":"olist","question":"订单共几笔？"}\n',
            encoding="utf-8",
        )
        bodies = []

        def respond(request):
            bodies.append(json.loads(request.content))
            return Response(200, json={
                "model": "gemini-4-hydrogen",
                "choices": [{"message": {"role": "assistant", "content": '{"action":"sql","sql":"SELECT COUNT(*) FROM orders"}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            })

        client = OpenAI(
            base_url="https://model.example/v1",
            api_key="test-key",
            http_client=Client(transport=MockTransport(respond)),
        )
        common = [
            "--db", str(self.database), "--catalog", str(DEMO_CATALOG),
            "--snapshot", str(self.snapshot), "--questions", str(questions),
            "--split", "dev", "--dataset", "olist", "--groups", "C",
        ]
        with (
            patch.dict("os.environ", {
                "LLM_BASE_URL": "https://model.example/v1",
                "LLM_API_KEY": "test-key",
                "LLM_MODEL_NAME": "gemini-4-hydrogen",
            }),
            patch("src.dataagent.eval.OpenAI", return_value=client) as openai_cls,
            patch.object(sys, "argv", [
                "eval", "generate", *common, "--reasoning-effort", "low",
                "--request-timeout", "90", "--request-delay", "0", "--max-retries", "2",
            ]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)

        self.assertEqual(openai_cls.call_args.kwargs["timeout"], 90.0)
        self.assertEqual(openai_cls.call_args.kwargs["max_retries"], 2)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(bodies[0]["reasoning_effort"], "low")
        self.assertNotIn("thinking", bodies[0])
        manifest, _ = load_snapshot(self.snapshot)
        self.assertEqual(manifest["reasoning_effort"], "low")
        self.assertEqual(manifest["thinking"], "provider_default")

        conflict_snapshot = self.directory / "conflict.jsonl"
        with (
            patch.object(sys, "argv", [
                "eval", "generate", "--db", str(self.database), "--catalog", str(DEMO_CATALOG),
                "--snapshot", str(conflict_snapshot), "--questions", str(questions),
                "--disable-thinking", "--reasoning-effort", "low",
            ]),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            main()
        self.assertFalse(conflict_snapshot.exists())

    def test_rate_limit_cooldown_retries_recover_from_429(self):
        questions = self.directory / "rate_limit_questions.jsonl"
        questions.write_text(
            '{"id":"q1","split":"dev","database":"olist","question":"订单共几笔？"}\n',
            encoding="utf-8",
        )
        attempts = []

        def respond(request):
            attempts.append(request.url.path)
            if len(attempts) == 1:
                return Response(429, json={"error": {"message": "rate limited"}})
            return Response(200, json={
                "model": "gemini-3.5-flash-lite",
                "choices": [{"message": {"role": "assistant", "content": '{"action":"sql","sql":"SELECT COUNT(*) FROM orders"}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            })

        client = OpenAI(
            base_url="https://model.example/v1",
            api_key="test-key",
            max_retries=0,
            http_client=Client(transport=MockTransport(respond)),
        )
        retry_snapshot = self.directory / "retry-first-pass.jsonl"
        with (
            patch.dict("os.environ", {
                "LLM_BASE_URL": "https://model.example/v1",
                "LLM_API_KEY": "test-key",
                "LLM_MODEL_NAME": "gemini-3.5-flash-lite",
            }),
            patch("src.dataagent.eval.OpenAI", return_value=client),
            patch.object(sys, "argv", [
                "eval", "generate", "--db", str(self.database), "--catalog", str(DEMO_CATALOG),
                "--snapshot", str(retry_snapshot), "--questions", str(questions),
                "--split", "dev", "--dataset", "olist", "--groups", "C",
                "--rate-limit-retries", "1", "--rate-limit-wait", "0",
            ]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(), 0)

        self.assertEqual(len(attempts), 2)
        _, rows = load_snapshot(retry_snapshot)
        self.assertIsNone(rows[0]["error"])
        self.assertEqual(rows[0]["draft"]["sql"], "SELECT COUNT(*) FROM orders")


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
