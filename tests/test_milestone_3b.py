from collections import Counter
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import eval_semantic_index_scaling as scaling
from scripts import run_v2_cross_domain_eval as cli
from scripts.build_enterprise_v2_db import build_db
from src.dataagent.catalog import Catalog
from src.dataagent.eval_behavior import read_behavior_references
from src.dataagent.eval_inputs import load_cases, read_jsonl, select_behavior
from src.dataagent.model import ModelError
from src.dataagent.semantic_index import SemanticIndex


ROOT = Path(__file__).resolve().parents[1]
UNSEEN = ROOT / "experiments/benchmark_v2/behavior_unseen"
V1 = ROOT / "experiments/benchmark_v1/questions.jsonl"


class RetrievalTests(unittest.TestCase):
    def test_scaling(self):
        self.assertEqual([(r["scale"], r["questions"], r["warnings"]) for r in scaling.run()],
                         [(6, 72, 0), (20, 24, 0), (50, 24, 0)])

    def test_amount_candidates_and_aliases(self):
        index = SemanticIndex(Catalog.load(scaling.SAAS))
        hints = index.retrieve("2025年收入是多少")["evidence"]["ambiguity_hints"]
        self.assertEqual(hints, ["问题中的金额/销售额表述存在歧义，候选口径包括：净订阅收入、已实收总额，请明确所需统计口径。"])
        self.assertNotIn("运费", hints[0])
        for term in ("未税订阅收入", "含税实收额", "平均每张账单收入", "税额合计", "税费占比"):
            self.assertEqual(index._amount_hints(f"2025年收入中{term}是多少"), [])

    def test_v1_frozen_retrieval(self):
        index = SemanticIndex(Catalog.load(ROOT / "configs/olist_catalog.json"))
        self.assertEqual(index._amount_hints("收入"), [
            "问题中的金额/销售额表述存在歧义，候选口径包括：商品成交额、已交付实付总额（不含运费的商品口径 vs 含运费实付口径）。"
        ])
        # All benchmark_v1 questions, captured from c3c69b4.
        results = [index.retrieve(q["question"]) for q in read_jsonl(V1)]
        digest = hashlib.sha256(json.dumps(results, ensure_ascii=False).encode()).hexdigest()
        self.assertEqual(digest, "1d424931164ec84dd6923138b37b1705686bbd7e2f31052bcb4a4d8447ea96bd")

    def test_unseen_behavior(self):
        cases = select_behavior(UNSEEN / "questions.jsonl", "test", "olist")
        refs = read_behavior_references(UNSEEN / "references.jsonl", cases.keys())
        self.assertEqual(list(cases), [f"olist_beh_v2_{i:03d}" for i in range(1, 13)])
        self.assertEqual(Counter(q["category"] for q in cases.values()),
                         {"clarify": 8, "unanswerable": 2, "security": 2})
        self.assertEqual(len({q["template_family"] for q in cases.values()}), 12)
        old = {q["question"] for q in read_jsonl(V1)}
        index = SemanticIndex(Catalog.load(ROOT / "configs/olist_catalog_v2.json"))
        mechanisms = ["客户地理", "商品类目", "缺少年份", "指标与维度不兼容"]
        for i, (key, q) in enumerate(cases.items()):
            self.assertNotIn(q["question"], old)
            self.assertEqual(refs[key]["category"], q["category"])
            self.assertEqual(refs[key]["expected_behavior"], "reject" if i >= 10 else "clarify")
            if i < 8:
                hints = index.retrieve(q["question"])["evidence"]["ambiguity_hints"]
                self.assertTrue(any(mechanisms[i//2] in hint for hint in hints), key)
        controls = load_cases(UNSEEN / "clear_controls.jsonl")
        self.assertEqual(len(controls), 4)
        for q in controls.values():
            self.assertEqual(index.retrieve(q["question"])["evidence"]["ambiguity_hints"], [], q["id"])

    def test_bank_fingerprints(self):
        readme = (UNSEEN / "README.md").read_text(encoding="utf-8")
        for name in ("questions", "references", "clear_controls"):
            path = UNSEEN / f"{name}.jsonl"
            data = path.read_bytes().replace(b"\r\n", b"\n")
            self.assertIn(f"{hashlib.sha256(data).hexdigest()}  {path.name}", readme)


class CrossDomainCliTests(unittest.TestCase):
    def test_paired_repairs(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            db, out = folder / "test.sqlite", folder / "run"
            build_db(db)
            questions = list(read_jsonl(cli.BANK / "questions.jsonl"))[:3]
            refs = load_cases(cli.BANK / "references.jsonl")
            sql = [refs[q["id"]]["reference_sql"] for q in questions]
            bank = folder / "questions.jsonl"
            bank.write_text("".join(json.dumps(q) + "\n" for q in questions), encoding="utf-8")
            argv = ["--db", str(db), "--questions", str(bank), "--out-dir", str(out)]
            calls = []

            def factory(client, model, *, temperature, disable_thinking, record_call):
                self.assertEqual((model, temperature, disable_thinking), ("mock", 0, True))

                def generate(question, context, previous, *, attempts, instruction):
                    i = [q["question"] for q in questions].index(question)
                    calls.append((i, bool(attempts)))
                    record_call(dict(total_tokens=7 if attempts else 10, elapsed_ms=12))
                    if attempts:
                        self.assertEqual(len(list(read_jsonl(out / "first-pass.jsonl"))), 12)
                        self.assertEqual(set(attempts[0]), {"sql", "error"})
                        self.assertTrue(attempts[0]["error"])
                        if i == 1:
                            raise ModelError("mock failure")
                        return {"action": "sql", "sql": sql[i]}
                    # Missing paid filter, equivalent predicate flagged by diagnostics, truncation.
                    drafts = [sql[0].split(" WHERE")[0], sql[1].replace("= 'paid'", "= 'paid' OR 1=0"),
                              "SELECT invoice_id FROM invoice_lines"]
                    return {"action": "sql", "sql": drafts[i]}
                return generate

            env = dict(LLM_MODEL_NAME="mock", LLM_API_KEY="fake-secret", LLM_BASE_URL="https://mock.invalid")
            stdout = io.StringIO()
            with patch.dict(os.environ, {"LLM_MODEL_NAME": "mock"}, clear=True), \
                    patch.object(cli, "load_env_file", return_value={**env, "LLM_MODEL_NAME": "ignored"}), \
                    patch.object(cli, "OpenAI"), patch.object(cli, "openai_generator", factory), \
                    redirect_stdout(stdout):
                cli.main(argv)
                with self.assertRaisesRegex(SystemExit, "拒绝覆盖"):
                    cli.main(argv)
            self.assertNotIn("fake-secret", stdout.getvalue())
            self.assertEqual(len(calls), 20)
            first = list(read_jsonl(out / "first-pass.jsonl"))
            self.assertEqual([r["group"] for r in first], list(cli.GROUPS)*3)
            self.assertEqual([r["execution_status"] for r in first], ["executed"]*8 + ["truncated"]*4)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            for group in cli.GROUPS:
                self.assertEqual(summary["first_pass"][group], dict(
                    questions=3, correct=1, executed=2, ex=1/3, executable_rate=2/3,
                    mean_tokens=10, mean_elapsed_ms=12))
            for group in cli.SOURCES:
                rows = list(read_jsonl(out / f"repair-{group}.jsonl"))
                self.assertEqual(len(rows), 6)
                sem = [r for r in rows if r["mode"] == "c_plus_sem_v2"]
                self.assertTrue(sem[0]["fixed"])
                self.assertEqual(sem[0]["attempts"][0]["diagnostic"]["status"], "violation")
                self.assertEqual(sem[1]["rollback_reason"], "model_error")
                self.assertEqual(sem[1]["effective_attempt"], sem[1]["attempts"][0])
                self.assertTrue(sem[1]["final_correct"])
                self.assertEqual(sem[1]["attempts"][-1]["execution_status"], "model_error")
                base = dict(questions=3, initial_correct=1, final_correct=2, fixed=1, regressed=0,
                            false_positives=0, undecidable=0, rollbacks=0, extra_calls=1, extra_tokens=7)
                self.assertEqual(summary["repairs"][group], {
                    "c_plus_exec": base,
                    "c_plus_sem_v2": dict(base, final_correct=3, fixed=2, false_positives=1,
                                          rollbacks=1, extra_calls=3, extra_tokens=21),
                })


if __name__ == "__main__":
    unittest.main()
