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

from src.dataagent import eval, eval_repair
from src.dataagent.eval_inputs import read_jsonl


ROOT = Path(__file__).resolve().parents[1]
STATUS = "WHERE o.order_status = 'delivered'"
COUNT = f"SELECT COUNT(*) FROM orders o {STATUS}"
ITEM_JOIN = "FROM orders o LEFT JOIN order_items i ON i.order_id = o.order_id"
AMOUNT = f"SELECT SUM(i.price) {ITEM_JOIN} {STATUS}"
FREIGHT = f"SELECT SUM(i.price + i.freight_value) {ITEM_JOIN} {STATUS}"
INNER_COUNT = (
    "SELECT COUNT(DISTINCT o.order_id) FROM orders o JOIN order_items i ON i.order_id = o.order_id "
    f"{STATUS}"
)
UNION = f"{COUNT} UNION {COUNT}"
MISSING = f"SELECT missing_column FROM orders o {STATUS}"
GOLD = "reference_secret_never_sent"
EXEC, SEM, RECHECK = eval_repair.MODES


def json_lines(path, rows):
    with path.open("w", encoding="utf-8") as target:
        for row in rows:
            eval.write_line(target, row)


def sql_draft(sql):
    return {"action": "sql", "sql": sql}


class RepairEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.root / "olist.sqlite"
        self.boundary = self.root / "boundary.sqlite"
        self.catalog = self.root / "catalog.json"
        self.questions = self.root / "questions.jsonl"
        self.references = self.root / "references.jsonl"
        self.first_pass = self.root / "first-pass.jsonl"
        self.repair_snapshot = self.root / "repair.jsonl"
        self.report = self.root / "report.json"
        for path in (self.db, self.boundary):
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.executescript("""
                    CREATE TABLE orders (order_id TEXT PRIMARY KEY, order_status TEXT);
                    CREATE TABLE order_items (
                        order_id TEXT REFERENCES orders, order_item_id INTEGER, price REAL,
                        freight_value REAL, PRIMARY KEY (order_id, order_item_id)
                    );
                    INSERT INTO orders VALUES ('one', 'delivered');
                    INSERT INTO order_items VALUES ('one', 1, 100, 30);
                """)
                connection.executemany(
                    "INSERT INTO orders VALUES (?, 'canceled')",
                    [(f"canceled{index}",) for index in range(201)],
                )
                if path == self.boundary:
                    connection.execute("INSERT INTO orders VALUES ('zero-items', 'delivered')")
        catalog = json.loads((ROOT / "configs" / "olist_catalog.json").read_text(encoding="utf-8"))
        catalog["tables"] = {
            name: {**catalog["tables"][name], "columns": {
                column: catalog["tables"][name]["columns"][column] for column in columns
            }}
            for name, columns in {
                "orders": ("order_id", "order_status"),
                "order_items": ("order_id", "order_item_id", "price", "freight_value"),
            }.items()
        }
        catalog["joins"] = [row for row in catalog["joins"] if row["right"] == "order_items"]
        catalog["value_mappings"] = {"orders.order_status": catalog["value_mappings"]["orders.order_status"]}
        self.catalog.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        self.common = ["--db", str(self.db), "--catalog", str(self.catalog)]
        self.environment = {
            "LLM_BASE_URL": "https://model.example/v1", "LLM_API_KEY": "mock-key", "LLM_MODEL_NAME": "mock",
        }

    def cli(self, module, step, *options):
        with patch.object(sys, "argv", [module.__name__, step, *self.common, *options]), redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 0)

    def model_client(self, handler):
        def respond(request):
            body = json.loads(request.content)
            self.assertNotIn(GOLD, json.dumps(body))
            draft = handler(json.loads(body["messages"][1]["content"]), body)
            return Response(200, json={
                "model": "mock-version",
                "choices": [{"message": {"role": "assistant", "content": json.dumps(draft)}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            })
        return OpenAI(
            base_url=self.environment["LLM_BASE_URL"], api_key=self.environment["LLM_API_KEY"],
            http_client=Client(transport=MockTransport(respond)),
        )

    def generate_first_pass(self, questions, handler, groups="C", *options):
        json_lines(self.questions, [
            {"id": identifier, "question": text, "reference_sql": GOLD, "split": "dev", "database": "olist"}
            for identifier, text in questions.items()
        ])
        with (
            patch.dict("os.environ", self.environment),
            patch.object(eval, "OpenAI", return_value=self.model_client(handler)),
            patch.object(eval, "read_references", side_effect=AssertionError("first pass loaded references")),
        ):
            self.cli(eval, "generate", "--questions", str(self.questions), "--groups", groups,
                     "--snapshot", str(self.first_pass), *options)

    def repair(self, handler, *options):
        with (
            patch.dict("os.environ", self.environment),
            patch.object(eval_repair, "OpenAI", return_value=self.model_client(handler)),
            patch.object(eval_repair, "read_references", side_effect=AssertionError("repair loaded references")),
        ):
            self.cli(eval_repair, "generate", "--questions", str(self.questions),
                     "--first-pass", str(self.first_pass), "--snapshot", str(self.repair_snapshot), *options)

    def score_repair(self, *options):
        with patch.object(eval_repair, "OpenAI", side_effect=AssertionError("score called a model")):
            self.cli(eval_repair, "score", "--first-pass", str(self.first_pass),
                     "--repair-snapshot", str(self.repair_snapshot), "--references", str(self.references),
                     "--report", str(self.report), *options)
        return json.loads(self.report.read_text(encoding="utf-8"))

    def test_ablation_cli_groups_change_one_factor_and_score_all_groups(self):
        prompts = []

        def handler(prompt, _body):
            prompts.append(prompt["catalog"])
            return sql_draft(COUNT)

        groups = ("C", "C_no_metrics", "C_no_values")
        self.generate_first_pass({"count": "已交付订单数是多少？"}, handler, ",".join(groups))
        manifest, rows = eval.load_snapshot(self.first_pass)
        self.assertEqual(tuple(manifest["groups"]), groups)
        self.assertEqual([row["group"] for row in rows], list(groups))
        baseline = prompts[0]
        for context, removed in zip(prompts[1:], ("metrics", "value_mappings"), strict=True):
            self.assertIn(removed, baseline["business_semantics"])
            self.assertEqual(context["schema"], baseline["schema"])
            self.assertEqual(context["business_semantics"], {
                key: value for key, value in baseline["business_semantics"].items() if key != removed
            })
        json_lines(self.references, [{"id": "count", "reference_sql": COUNT, "ordered": False}])
        self.cli(eval, "score", "--references", str(self.references), "--snapshot", str(self.first_pass),
                 "--report", str(self.report))
        summary = json.loads(self.report.read_text(encoding="utf-8"))["summary"]
        self.assertEqual(tuple(summary), groups)
        self.assertTrue(all(row["correct"] == 1 for row in summary.values()))

    def test_legacy_first_pass_uses_abc_when_manifest_has_no_groups(self):
        self.generate_first_pass({"count": "已交付订单数"}, lambda *_: sql_draft(COUNT), "A,B,C")
        rows = list(read_jsonl(self.first_pass))
        del rows[0]["groups"]
        json_lines(self.first_pass, rows)
        self.assertEqual(eval.load_snapshot(self.first_pass)[0]["groups"], ["A", "B", "C"])

    def test_repair_and_score_with_equal_budget_and_separate_boundary_results(self):
        question_rows = {
            "execution": ("执行报错题的已交付订单数", MISSING, COUNT),
            "freight": ("商品成交额是多少", FREIGHT, AMOUNT),
            "zero_items": ("零明细边界题的已交付订单数", INNER_COUNT, COUNT),
            "undecidable": ("集合操作题的已交付订单数", UNION, COUNT),
            "clarify": ("澄清题的已交付订单数", None, COUNT),
            "model_error": ("模型错误题的已交付订单数", None, COUNT),
            "truncated": ("截断题的已交付订单数", "SELECT order_id FROM orders", COUNT),
        }
        drafts = {
            question: sql_draft(initial) if initial else (
                {"action": "clarify", "message": "请补充？"} if identifier == "clarify" else {})
            for identifier, (question, initial, _) in question_rows.items()
        }
        self.generate_first_pass(
            {identifier: row[0] for identifier, row in question_rows.items()},
            lambda prompt, _body: drafts[prompt["question"]], "C", "--disable-thinking", "--temperature", "0.4",
        )
        json_lines(self.references, [
            {"id": identifier, "reference_sql": reference.replace(" FROM ", f" AS {GOLD} FROM ", 1),
             "ordered": False, "boundary_check": identifier in ("zero_items", "freight")}
            for identifier, (_, _, reference) in question_rows.items()
        ])
        seen = []
        second_bad_freight = FREIGHT.replace("SUM(", "ROUND(SUM(").replace("freight_value)", "freight_value), 2)")

        def repair_response(prompt, body):
            self.assertEqual(body["temperature"], 0.4)
            self.assertEqual(body["thinking"], {"type": "disabled"})
            self.assertNotIn("previous_attempt", prompt)
            history = prompt["attempts"]
            seen.append(prompt)
            if prompt["question"] == question_rows["execution"][0]:
                self.assertEqual(len(history), 1)
                self.assertEqual(history[0]["sql"], MISSING)
                self.assertIn("missing_column", history[0]["error"])
                self.assertNotIn("instruction", prompt)
                return sql_draft(COUNT)
            if "instruction" in prompt:
                self.assertEqual(len(history), 1)
                self.assertIsNone(history[0]["error"])
                self.assertEqual(prompt["instruction"], eval_repair.RECHECK_INSTRUCTION)
                if prompt["question"] == question_rows["freight"][0]:
                    return sql_draft(FREIGHT)
                self.assertEqual(prompt["question"], question_rows["zero_items"][0])
                return sql_draft(COUNT)
            if prompt["question"] == question_rows["freight"][0]:
                self.assertEqual(history[0]["sql"], FREIGHT)
                self.assertIn("运费", history[0]["error"])
                if len(history) == 1:
                    return sql_draft(second_bad_freight)
                self.assertEqual(len(history), 2)
                self.assertEqual(history[1]["sql"], second_bad_freight)
                self.assertIn("运费", history[1]["error"])
                return sql_draft(AMOUNT)
            self.assertEqual(prompt["question"], question_rows["zero_items"][0])
            self.assertEqual(len(history), 1)
            self.assertIn("零明细订单", history[0]["error"])
            return sql_draft(COUNT.replace("COUNT(*)", "COUNT(*) + 1"))

        self.repair(repair_response)
        self.assertEqual(len(seen), 7)
        manifest, *repair_rows, footer = read_jsonl(self.repair_snapshot)
        self.assertEqual(manifest["first_pass_sha256"], eval.file_hash(self.first_pass))
        self.assertEqual(footer["triggered_subset"], ["freight", "zero_items"])
        attempts = {(row["id"], row["mode"]): row for row in repair_rows}
        self.assertEqual(attempts["undecidable", SEM]["initial_diagnostic_status"], "undecidable")
        self.assertTrue(attempts["undecidable", SEM]["undecidable_reason"])
        self.assertEqual(attempts["undecidable", SEM]["final_sql"], UNION)
        self.assertEqual(attempts["freight", EXEC]["final_sql"], FREIGHT)
        self.assertEqual(attempts["freight", SEM]["final_sql"], AMOUNT)
        for identifier in ("truncated", "undecidable", "clarify", "model_error"):
            self.assertEqual(attempts[identifier, SEM]["extra_calls"], 0)
            self.assertNotIn((identifier, RECHECK), attempts)
        self.assertIsNone(attempts["truncated", SEM]["initial_diagnostic_status"])
        self.assertEqual(attempts["truncated", SEM]["attempts"][0]["execution_status"], "truncated")
        self.assertEqual(attempts["model_error", SEM]["attempts"][0]["execution_status"], "model_error")

        report = self.score_repair("--boundary-db", str(self.boundary))
        summary = report["summary"]
        self.assertEqual(report["references_sha256"], eval.file_hash(self.references))
        self.assertEqual(report["repair_snapshot_sha256"], eval.file_hash(self.repair_snapshot))
        self.assertEqual(report["boundary_database_sha256"], eval.database_hash(self.boundary))
        self.assertEqual(summary[EXEC]["fixed"], 1)
        self.assertEqual(summary[SEM]["fixed"], 2)
        self.assertEqual(summary[SEM]["regressed"], 1)
        self.assertEqual(summary[SEM]["false_positives"], 1)
        self.assertEqual(summary[SEM]["undecidable_count"], 1)
        self.assertEqual(summary[SEM]["triggered_count"], 3)
        self.assertEqual(summary[SEM]["initial_correct"], 2)
        self.assertEqual(summary[SEM]["final_correct"], 3)
        self.assertAlmostEqual(summary[SEM]["execution_accuracy"], 3 / 7)
        self.assertEqual(summary[SEM]["extra_calls"], 4)
        self.assertEqual(summary[SEM]["extra_input_tokens"], 48)
        self.assertEqual(summary[SEM]["extra_output_tokens"], 20)
        self.assertEqual(summary[SEM]["extra_total_tokens"], 68)
        self.assertGreaterEqual(summary[SEM]["extra_elapsed_ms"], 0)
        self.assertEqual(summary[RECHECK]["questions"], 2)
        self.assertEqual(summary[RECHECK]["extra_calls"], 2)
        self.assertEqual(report["boundary_summary"][SEM]["questions"], 2)
        self.assertEqual(report["boundary_summary"][SEM]["false_positives"], 0)
        self.assertEqual(report["boundary_summary"][RECHECK]["fixed"], 1)
        real = report["triggered_subset"]["real"]["comparisons"]
        self.assertEqual(real["c_plus_sem_first_repair"]["c_plus_sem_correct"], 0)
        self.assertEqual(real["c_plus_sem_first_repair"]["equal_budget_correct"], 1)
        self.assertEqual(real["c_plus_sem_final"]["c_plus_sem_only_correct"], 1)
        self.assertEqual(real["c_plus_sem_final"]["equal_budget_only_correct"], 1)
        boundary = report["triggered_subset"]["boundary"]["pairs"]
        self.assertEqual([row["initial"] for row in boundary], ["wrong_result", "wrong_result"])

    def test_rejects_changed_question_inputs_and_first_pass_provenance(self):
        self.generate_first_pass({"count": "已交付订单数"}, lambda *_: sql_draft(COUNT))
        original_questions = self.questions.read_text(encoding="utf-8")
        self.questions.write_text(original_questions.replace("已交付", "其他"), encoding="utf-8")
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.repair(lambda *_: self.fail("repair unexpectedly called the model"))
        self.assertIn("题目 ID 或题干", error.getvalue())
        self.assertFalse(self.repair_snapshot.exists())
        self.questions.write_text(original_questions, encoding="utf-8")
        original_catalog = self.catalog.read_text(encoding="utf-8")
        self.catalog.write_text(original_catalog + "\n", encoding="utf-8")
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.repair(lambda *_: self.fail("repair unexpectedly called the model"))
        self.assertIn("语义目录与首次输出快照不一致", error.getvalue())
        self.catalog.write_text(original_catalog, encoding="utf-8")
        self.repair(lambda *_: self.fail("correct first pass triggered a repair"))
        json_lines(self.references, [{"id": "count", "reference_sql": COUNT, "ordered": False}])
        original_snapshot = self.first_pass.read_bytes()
        snapshot = list(read_jsonl(self.first_pass))
        snapshot[0]["temperature"] = 0.7
        json_lines(self.first_pass, snapshot)
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.score_repair()
        self.assertIn("修正快照与首次输出快照", error.getvalue())
        self.assertFalse(self.report.exists())
        self.first_pass.write_bytes(original_snapshot)
        repair_rows = list(read_jsonl(self.repair_snapshot))
        repair_rows[1]["final_sql"] = COUNT.replace("COUNT(*)", "COUNT(*) + 1")
        json_lines(self.repair_snapshot, repair_rows)
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            self.score_repair()
        self.assertIn("修正快照的内容指纹不匹配", error.getvalue())
        self.assertFalse(self.report.exists())

    def test_semantic_repair_switches_to_execution_feedback_and_respects_budget(self):
        self.generate_first_pass({"freight": "商品成交额"}, lambda *_: sql_draft(FREIGHT), "C_no_metrics")
        history = []

        def respond(prompt, _body):
            self.assertNotIn("metrics", prompt["catalog"]["business_semantics"])
            history.append(prompt["attempts"])
            return sql_draft(MISSING)

        self.repair(respond, "--source-group", "C_no_metrics", "--modes", SEM)
        self.assertEqual(len(history), 2)
        self.assertIn("运费", history[0][0]["error"])
        self.assertEqual(history[1][0], history[0][0])
        self.assertEqual(history[1][1]["sql"], MISSING)
        self.assertIn("missing_column", history[1][1]["error"])
        _, row, _ = read_jsonl(self.repair_snapshot)
        self.assertEqual(row["extra_calls"], 2)
        self.assertEqual(row["attempts"][-1]["execution_status"], "execution_error")

    def test_recheck_uses_one_call_when_semantic_repair_budget_is_zero(self):
        self.generate_first_pass({"freight": "商品成交额"}, lambda *_: sql_draft(FREIGHT))
        self.repair(lambda *_: sql_draft(AMOUNT), "--repairs", "0", "--modes", f"{SEM},{RECHECK}")
        json_lines(self.references, [{"id": "freight", "reference_sql": AMOUNT, "ordered": False}])
        report = self.score_repair()
        self.assertEqual(report["summary"][SEM]["extra_calls"], 0)
        self.assertEqual(report["summary"][RECHECK]["extra_calls"], 1)
        pairs = report["triggered_subset"]["real"]["comparisons"]
        self.assertEqual(pairs["c_plus_sem_first_repair"]["questions"], 0)
        self.assertEqual(pairs["c_plus_sem_final"]["questions"], 1)

    def test_repair_inherits_reasoning_effort_and_accepts_request_timeout(self):
        self.generate_first_pass(
            {"freight": "商品成交额"},
            lambda *_: sql_draft(FREIGHT),
            "C",
            "--reasoning-effort", "low",
            "--request-timeout", "75",
        )
        bodies = []

        def respond(request):
            body = json.loads(request.content)
            bodies.append(body)
            return Response(200, json={
                "model": "gemini-4-hydrogen",
                "choices": [{"message": {"role": "assistant", "content": json.dumps(sql_draft(AMOUNT))}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            })

        client = OpenAI(
            base_url=self.environment["LLM_BASE_URL"],
            api_key=self.environment["LLM_API_KEY"],
            http_client=Client(transport=MockTransport(respond)),
        )
        with (
            patch.dict("os.environ", self.environment),
            patch.object(eval_repair, "OpenAI", return_value=client) as openai_cls,
            patch.object(eval_repair, "read_references", side_effect=AssertionError("repair loaded references")),
        ):
            self.cli(
                eval_repair, "generate",
                "--questions", str(self.questions),
                "--first-pass", str(self.first_pass),
                "--snapshot", str(self.repair_snapshot),
                "--modes", SEM,
                "--request-timeout", "90",
                "--request-delay", "0",
                "--max-retries", "2",
            )

        self.assertEqual(openai_cls.call_args.kwargs["timeout"], 90.0)
        self.assertEqual(openai_cls.call_args.kwargs["max_retries"], 2)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(bodies[0]["reasoning_effort"], "low")
        self.assertNotIn("thinking", bodies[0])
        manifest, *_ = read_jsonl(self.repair_snapshot)
        self.assertEqual(manifest["reasoning_effort"], "low")
        self.assertEqual(manifest["thinking"], "provider_default")
