"""Evaluate SaaS SQL generation, then compare paired repairs on frozen first passes."""

import argparse
from dataclasses import asdict
import json
import math
from pathlib import Path
from statistics import mean
import sys
from time import monotonic

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.probe_llm import load_env_file, resolve_setting
from src.dataagent.catalog import Catalog
from src.dataagent.eval import DEFAULT_TOLERANCE, ReferenceQuery, database_hash, expected_result, file_hash, write_line
from src.dataagent.eval_context import build_contexts
from src.dataagent.eval_inputs import load_cases, read_jsonl, select_answerable
from src.dataagent.eval_results import equivalent as results_match
from src.dataagent.model import ModelError, openai_generator
from src.dataagent.repair_guard_v2 import run_guarded_repair
from src.dataagent.semantic_diagnostics_v2 import diagnose_sql_v2
from src.dataagent.sqlite_query import MAX_ROWS, QueryError, SQLiteQuery


BANK = ROOT / "experiments/benchmark_cross_domain_v2"
GROUPS = ("A", "B", "C", "C_no_metrics")
SOURCES = ("C", "C_no_metrics")
MODES = {"c_plus_exec": False, "c_plus_sem_v2": True}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "workspace/enterprise_saas_v2.sqlite")
    parser.add_argument("--catalog", type=Path, default=ROOT / "configs/enterprise_saas_catalog_v2.json")
    parser.add_argument("--questions", type=Path, default=BANK / "questions.jsonl")
    parser.add_argument("--references", type=Path, default=BANK / "references.jsonl")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "workspace/eval/cross_domain_saas_v2_deepseek_flash/run01")
    parser.add_argument("--model")
    parser.add_argument("--repairs", type=int, default=2)
    parser.add_argument("--query-timeout", type=float, default=10)
    parser.add_argument("--request-timeout", type=float, default=60)
    parser.add_argument("--max-retries", type=int, default=2)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--disable-thinking", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args(argv)
    if args.repairs < 0 or args.max_retries < 0 or not 0 <= args.temperature <= 2:
        parser.error("修正次数和重试次数须非负，温度须在 0 到 2 之间。")
    if not all(math.isfinite(t) and t > 0 for t in (args.query_timeout, args.request_timeout)):
        parser.error("超时须为正且有限。")
    return args


def make_ask(generate, usage, question, context):
    def ask(history=None, instruction=None):
        usage.clear()
        start = monotonic()
        try:
            draft = generate(question, context, None, attempts=history, instruction=instruction)
        except ModelError:
            # Never persist provider error text. A failed call is still an attempt.
            draft = None
        return dict(draft=draft, tokens=usage.get("total_tokens"),
                    elapsed_ms=usage.get("elapsed_ms", round((monotonic() - start) * 1000)))
    return ask


def diagnose(row, catalog, question):
    if row["execution_status"] != "executed":
        return row
    report = diagnose_sql_v2(row["draft"]["sql"], catalog, question=question)
    return {**row, "diagnostic": asdict(report)}


def make_assessor(executor, catalog, question, expected, reference):
    def assess(attempt, *, semantic=False):
        draft = attempt["draft"]
        row = dict(attempt, correct=False, execution_error=None, diagnostic=None)
        if not draft or draft["action"] != "sql":
            return dict(row, execution_status="clarification" if draft else "model_error")
        try:
            result = executor.execute(draft["sql"])
        except QueryError as error:
            return dict(row, execution_status="execution_error", execution_error=str(error))
        if result["truncated"]:
            # The guard uses execution_error as the feedback channel for both failures.
            return dict(row, execution_status="truncated",
                        execution_error=f"查询结果超过 {MAX_ROWS} 行，已截断。请检查聚合粒度。")
        row.update(execution_status="executed", correct=results_match(
            result, expected, ordered=reference.ordered, abs_tolerance=reference.abs_tolerance))
        return diagnose(row, catalog, question) if semantic else row
    return assess


def total(values):
    # Missing provider usage must not be counted as zero.
    return None if None in values else sum(values)


def repair(first, mode, ask, assess, catalog, question, budget):
    semantic = MODES[mode]
    initial = diagnose(first, catalog, question) if semantic else first
    trace = run_guarded_repair(initial, budget, ask, assess, semantic=semantic)
    attempts = trace["attempts"]
    before, after = first["correct"], trace["effective_attempt"]["correct"]
    return dict(
        id=first["id"], group=first["group"], mode=mode, **trace,
        initial_correct=before, final_correct=after,
        fixed=not before and after, regressed=before and not after,
        false_positive=before and len(attempts) > 1,
        undecidable=any((a["diagnostic"] or {}).get("status") == "undecidable" for a in attempts),
        extra_calls=len(attempts) - 1, extra_tokens=total([a["tokens"] for a in attempts[1:]]),
    )


def first_summary(rows):
    n = len(rows)
    correct = sum(r["correct"] for r in rows)
    executed = sum(r["execution_status"] == "executed" for r in rows)
    tokens = total([r["tokens"] for r in rows])
    return dict(questions=n, correct=correct, executed=executed, ex=correct/n,
                executable_rate=executed/n, mean_tokens=None if tokens is None else tokens/n,
                mean_elapsed_ms=mean(r["elapsed_ms"] for r in rows))


def repair_summary(rows):
    counts = {k: sum(r[k] for r in rows) for k in (
        "initial_correct", "final_correct", "fixed", "regressed", "undecidable", "extra_calls")}
    return dict(questions=len(rows), **counts,
                false_positives=sum(r["false_positive"] for r in rows),
                rollbacks=sum(r["rollback_triggered"] for r in rows),
                extra_tokens=total([r["extra_tokens"] for r in rows]))


def evaluate(args, generate, usage):
    out = args.out_dir
    first_path = out / "first-pass.jsonl"
    summary_path = out / "summary.json"
    paths = {group: out / f"repair-{group}.jsonl" for group in SOURCES}
    if any(path.exists() for path in (first_path, summary_path, *paths.values())):
        raise FileExistsError("输出文件已存在，请指定新的 --out-dir。")

    inputs = dict(database=database_hash(args.db), catalog=file_hash(args.catalog),
                  questions=file_hash(args.questions), references=file_hash(args.references))
    catalog = Catalog.load(args.catalog)
    contexts = build_contexts(args.db, catalog, GROUPS)
    executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
    cases = select_answerable(args.questions, None, "enterprise_saas")
    refs = load_cases(args.references)
    assessors = {}
    for key, case in cases.items():
        ref = refs[key]
        # SaaS references omit ordering. Compare multisets with the repository tolerance.
        reference = ReferenceQuery(ref["reference_sql"], ref.get("ordered", False),
                                   ref.get("abs_tolerance", DEFAULT_TOLERANCE), False)
        expected = expected_result(executor, key, reference)
        assessors[key] = make_assessor(executor, catalog, case["question"], expected, reference)

    out.mkdir(parents=True, exist_ok=True)
    with first_path.open("x", encoding="utf-8") as stream:
        for key, case in cases.items():
            for group in GROUPS:
                ask = make_ask(generate, usage, case["question"], contexts[group])
                write_line(stream, dict(id=key, group=group, **assessors[key](ask())))
                stream.flush()

    inputs["first_pass"] = file_hash(first_path)
    frozen = list(read_jsonl(first_path))
    summary = {
        "sha256": inputs,
        "settings": {k: v for k, v in vars(args).items() if not isinstance(v, Path)},
        "first_pass": {g: first_summary([r for r in frozen if r["group"] == g]) for g in GROUPS},
        "repairs": {},
    }
    for group, path in paths.items():
        rows = []
        with path.open("x", encoding="utf-8") as stream:
            for first in frozen:
                if first["group"] != group:
                    continue
                key = first["id"]
                question = cases[key]["question"]
                ask = make_ask(generate, usage, question, contexts[group])
                for mode in MODES:
                    row = repair(first, mode, ask, assessors[key], catalog, question, args.repairs)
                    write_line(stream, row)
                    stream.flush()
                    rows.append(row)
        summary["repairs"][group] = {
            mode: repair_summary([row for row in rows if row["mode"] == mode]) for mode in MODES
        }
    if database_hash(args.db) != inputs["database"] or file_hash(first_path) != inputs["first_pass"]:
        raise ValueError("数据库或首次输出在评测期间发生变化。")
    with summary_path.open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return summary


def print_summary(summary):
    print("| 首次生成 | EX | 可执行率 | 平均 Token | 平均耗时 ms |")
    print("|---|---:|---:|---:|---:|")
    for group, row in summary["first_pass"].items():
        tokens = "N/A" if row["mean_tokens"] is None else f"{row['mean_tokens']:.1f}"
        print(f"| {group} | {row['ex']:.2%} | {row['executable_rate']:.2%} | "
              f"{tokens} | {row['mean_elapsed_ms']:.1f} |")
    print("\n| 来源 | 修正策略 | 初始正确 | 最终正确 | fixed | regressed | false_positives | "
          "undecidable | rollbacks | 额外调用 | 额外 Token |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for group, modes in summary["repairs"].items():
        for mode, row in modes.items():
            tokens = row["extra_tokens"] if row["extra_tokens"] is not None else "N/A"
            print(f"| {group} | {mode} | {row['initial_correct']} | {row['final_correct']} | "
                  f"{row['fixed']} | {row['regressed']} | {row['false_positives']} | "
                  f"{row['undecidable']} | {row['rollbacks']} | {row['extra_calls']} | {tokens} |")


def main(argv=None):
    args = parse_args(argv)
    env = load_env_file(ROOT / ".env")
    args.model = args.model or resolve_setting("LLM_MODEL_NAME", env)
    url = resolve_setting("LLM_BASE_URL", env)
    key = resolve_setting("LLM_API_KEY", env)
    if not all((args.model, url, key)):
        raise SystemExit("缺少 LLM_MODEL_NAME、LLM_BASE_URL 或 LLM_API_KEY。")
    usage = {}
    with OpenAI(api_key=key, base_url=url, timeout=args.request_timeout, max_retries=args.max_retries) as client:
        generate = openai_generator(client, args.model, temperature=args.temperature,
                                    disable_thinking=args.disable_thinking, record_call=usage.update)
        try:
            summary = evaluate(args, generate, usage)
        except FileExistsError as error:
            raise SystemExit("拒绝覆盖已有文件，请指定新的 --out-dir。") from error
    print_summary(summary)


if __name__ == "__main__":
    main()
