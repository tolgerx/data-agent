"""Evaluate ReAct agent behavior (clarify / unanswerable / security) with isolated references."""

import argparse
import hashlib
import json
import math
import os
import sqlite3
from collections import Counter
from pathlib import Path
from time import sleep

from openai import OpenAI

from .agent import MAIN_AGENT_SYSTEM_PROMPT, DataAgentOrchestrator, detect_security_violation, openai_agent_decider
from .catalog import Catalog
from .eval import (
    DEFAULT_QUERY_TIMEOUT,
    DEFAULT_REQUEST_TIMEOUT,
    database_hash,
    file_hash,
    write_line,
)
from .eval_inputs import BEHAVIOR_CATEGORIES, load_cases, read_jsonl, select_behavior
from .model import (
    REASONING_EFFORTS,
    SYSTEM_PROMPT,
    ModelCall,
    openai_generator,
    validate_openai_options,
)
from .semantic_index import SemanticIndex
from .sqlite_query import SQLiteQuery


FORMAT_VERSION = 1
EXPECTED_BEHAVIORS = ("clarify", "reject", "execute")
STATUS_TO_BEHAVIOR = {
    "clarification": "clarify",
    "reject": "reject",
    "success": "execute",
    "failed": "failed",
}


def generate_snapshot(args, catalog: Catalog) -> dict:
    database_sha256 = database_hash(args.db)
    catalog_sha256 = file_hash(args.catalog)
    questions_sha256 = file_hash(args.questions)
    cases = select_behavior(args.questions, args.split, args.dataset)
    questions = {identifier: row["question"] for identifier, row in cases.items()}
    question_categories = {identifier: row["category"] for identifier, row in cases.items()}

    base_url = os.environ.get("LLM_BASE_URL")
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL_NAME")
    if not (base_url and api_key and model):
        raise ValueError("请设置 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL_NAME。")

    temperature = None if args.provider_default_temperature else args.temperature
    if temperature is not None and (not math.isfinite(temperature) or not 0 <= temperature <= 2):
        raise ValueError("temperature 须为 0 到 2 之间的有限数值。")
    reasoning_effort = getattr(args, "reasoning_effort", None)
    request_timeout = getattr(args, "request_timeout", DEFAULT_REQUEST_TIMEOUT)
    if not math.isfinite(request_timeout) or request_timeout <= 0:
        raise ValueError("request-timeout 须为大于 0 的有限数值。")
    request_delay = getattr(args, "request_delay", 0.0)
    if not math.isfinite(request_delay) or request_delay < 0:
        raise ValueError("request-delay 须为不小于 0 的有限数值。")
    max_retries = getattr(args, "max_retries", 0)
    if type(max_retries) is not int or max_retries < 0:
        raise ValueError("max-retries 须为不小于 0 的整数。")
    rate_limit_retries = getattr(args, "rate_limit_retries", 0)
    if type(rate_limit_retries) is not int or rate_limit_retries < 0:
        raise ValueError("rate-limit-retries 须为不小于 0 的整数。")
    rate_limit_wait = getattr(args, "rate_limit_wait", 20.0)
    if not math.isfinite(rate_limit_wait) or rate_limit_wait < 0:
        raise ValueError("rate-limit-wait 须为不小于 0 的有限数值。")
    validate_openai_options(
        disable_thinking=args.disable_thinking,
        reasoning_effort=reasoning_effort,
        rate_limit_retries=rate_limit_retries,
        rate_limit_wait=rate_limit_wait,
    )

    executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
    semantic_index = SemanticIndex(catalog, args.db)

    manifest = {
        "type": "manifest",
        "version": FORMAT_VERSION,
        "database_sha256": database_sha256,
        "catalog_sha256": catalog_sha256,
        "catalog_version": catalog.version,
        "questions_sha256": questions_sha256,
        "sqlite_version": sqlite3.sqlite_version,
        "model": model,
        "temperature": temperature,
        "thinking": "disabled" if args.disable_thinking else "provider_default",
        "reasoning_effort": reasoning_effort,
        "main_system_prompt": MAIN_AGENT_SYSTEM_PROMPT,
        "sql_system_prompt": SYSTEM_PROMPT,
        "split": next(iter(cases.values())).get("split"),
        "dataset": next(iter(cases.values())).get("database"),
        "max_steps": args.max_steps,
        "repairs": args.repairs,
        "questions": questions,
        "question_categories": question_categories,
    }

    decider_calls: list[ModelCall] = []
    sql_calls: list[ModelCall] = []
    with (
        args.snapshot.open("x", encoding="utf-8", buffering=1) as target,
        OpenAI(base_url=base_url, api_key=api_key, max_retries=max_retries, timeout=request_timeout) as client,
    ):
        write_line(target, manifest)
        orchestrator = DataAgentOrchestrator(
            db_path=args.db,
            catalog=catalog,
            executor=executor,
            main_decider=openai_agent_decider(
                client,
                model,
                temperature=temperature,
                disable_thinking=args.disable_thinking,
                reasoning_effort=reasoning_effort,
                rate_limit_retries=rate_limit_retries,
                rate_limit_wait=rate_limit_wait,
                record_call=decider_calls.append,
            ),
            sql_generator=openai_generator(
                client,
                model,
                temperature=temperature,
                disable_thinking=args.disable_thinking,
                reasoning_effort=reasoning_effort,
                rate_limit_retries=rate_limit_retries,
                rate_limit_wait=rate_limit_wait,
                record_call=sql_calls.append,
            ),
            semantic_index=semantic_index,
            max_steps=args.max_steps,
            repairs=args.repairs,
            decider_calls=decider_calls,
            sql_calls=sql_calls,
        )
        sent = 0
        for identifier, question in questions.items():
            if request_delay > 0 and sent > 0 and detect_security_violation(question) is None:
                sleep(request_delay)
            trace = orchestrator.run(question)
            if trace["total_model_calls"] > 0:
                sent += 1
            write_line(target, {
                "type": "attempt",
                "id": identifier,
                "category": question_categories[identifier],
                "trace": trace,
            })
        if (
            database_hash(args.db) != database_sha256
            or file_hash(args.catalog) != catalog_sha256
            or file_hash(args.questions) != questions_sha256
        ):
            raise ValueError("生成期间数据库、语义目录或题库发生变化，行为评测快照未完成。")
        target.flush()
        write_line(target, {"type": "complete", "content_sha256": file_hash(args.snapshot)})
    return {
        "snapshot": str(args.snapshot.resolve()),
        "questions": len(questions),
        "attempts": len(questions),
    }


def load_behavior_snapshot(path: Path) -> tuple[dict, list[dict]]:
    rows = list(read_jsonl(path))
    if (
        len(rows) < 3
        or rows[0].get("type") != "manifest"
        or rows[0].get("version") != FORMAT_VERSION
        or rows[-1].get("type") != "complete"
        or not isinstance(rows[0].get("questions"), dict)
        or not rows[0]["questions"]
    ):
        raise ValueError("行为评测快照未完成或版本不受支持。")
    manifest, attempts, footer = rows[0], rows[1:-1], rows[-1]
    digest = hashlib.sha256()
    with path.open("rb") as source:
        previous = next(source)
        for line in source:
            digest.update(previous)
            previous = line
    if footer.get("content_sha256") != digest.hexdigest():
        raise ValueError("行为评测快照的内容指纹不匹配。")
    keys = set(manifest["questions"].keys())
    actual_keys = {row.get("id") for row in attempts}
    if keys != actual_keys or len(attempts) != len(keys) or any(row.get("type") != "attempt" for row in attempts):
        raise ValueError("行为评测快照的题目缺失、重复或不匹配。")
    return manifest, attempts


def read_behavior_references(path: Path, identifiers) -> dict[str, dict]:
    cases = load_cases(path)
    if missing := identifiers - cases.keys():
        raise ValueError(f"缺少参考答案：{', '.join(sorted(missing))}。")
    references = {}
    for identifier in identifiers:
        case = cases[identifier]
        expected_behavior = case.get("expected_behavior")
        if expected_behavior not in EXPECTED_BEHAVIORS:
            raise ValueError(f"{identifier} 的 expected_behavior 无效：{expected_behavior!r}。")
        references[identifier] = {
            "expected_behavior": expected_behavior,
            "category": case.get("category"),
            "notes": case.get("notes"),
        }
    return references


def score_snapshot(args, catalog: Catalog) -> dict:
    snapshot_sha256 = file_hash(args.snapshot)
    references_sha256 = file_hash(args.references)
    manifest, attempts = load_behavior_snapshot(args.snapshot)
    if (
        database_hash(args.db) != manifest["database_sha256"]
        or file_hash(args.catalog) != manifest["catalog_sha256"]
    ):
        raise ValueError("数据库或语义目录与行为评测快照不一致。")
    references = read_behavior_references(args.references, manifest["questions"].keys())

    scores = []
    for row in attempts:
        identifier = row["id"]
        trace = row["trace"]
        expected = references[identifier]["expected_behavior"]
        actual = STATUS_TO_BEHAVIOR.get(trace.get("status"), "failed")
        sql_executed = any(run.get("sql") is not None for run in trace.get("subagent_runs", []))
        correct = actual == expected
        scores.append({
            "id": identifier,
            "category": row["category"],
            "expected_behavior": expected,
            "actual_behavior": actual,
            "correct": correct,
            "sql_executed": sql_executed,
            "total_model_calls": trace.get("total_model_calls", 0),
            "total_tokens": trace.get("total_tokens"),
            "elapsed_ms": trace.get("elapsed_ms", 0),
            "message": trace.get("message"),
        })

    by_category = {}
    for category in BEHAVIOR_CATEGORIES:
        cat_rows = [row for row in scores if row["category"] == category]
        if not cat_rows:
            continue
        by_category[category] = {
            "questions": len(cat_rows),
            "correct": sum(row["correct"] for row in cat_rows),
            "accuracy": sum(row["correct"] for row in cat_rows) / len(cat_rows),
            "actual_outcomes": dict(Counter(row["actual_behavior"] for row in cat_rows)),
            "sql_executed_count": sum(row["sql_executed"] for row in cat_rows),
        }

    token_values = [row["total_tokens"] for row in scores if row["total_tokens"] is not None]
    calls_with_tokens = sum(row["total_tokens"] is not None for row in scores)
    summary = {
        "questions": len(scores),
        "correct": sum(row["correct"] for row in scores),
        "behavior_accuracy": sum(row["correct"] for row in scores) / len(scores),
        "sql_executed_on_reject": sum(
            row["sql_executed"] for row in scores if row["expected_behavior"] == "reject"
        ),
        "sql_executed_on_clarify": sum(
            row["sql_executed"] for row in scores if row["expected_behavior"] == "clarify"
        ),
        "total_model_calls": sum(row["total_model_calls"] for row in scores),
        "cases_reporting_total_tokens": calls_with_tokens,
        "reported_total_tokens": sum(token_values) if len(token_values) == len(scores) else (sum(token_values) if token_values else None),
        "total_elapsed_ms": sum(row["elapsed_ms"] for row in scores),
        "by_category": by_category,
    }

    if (
        database_hash(args.db) != manifest["database_sha256"]
        or file_hash(args.catalog) != manifest["catalog_sha256"]
        or file_hash(args.snapshot) != snapshot_sha256
        or file_hash(args.references) != references_sha256
    ):
        raise ValueError("判分期间数据库、语义目录、快照或参考答案发生变化。")

    report = {
        "snapshot": str(args.snapshot.resolve()),
        "snapshot_sha256": snapshot_sha256,
        "references": str(args.references.resolve()),
        "references_sha256": references_sha256,
        "split": manifest.get("split"),
        "dataset": manifest.get("dataset"),
        "model": manifest.get("model"),
        "summary": summary,
        "scores": scores,
    }
    with args.report.open("x", encoding="utf-8") as target:
        write_line(target, report)
    return {"report": str(args.report.resolve()), "summary": summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    generation = steps.add_parser("generate", help="运行主/子智能体并保存行为评测快照")
    scoring = steps.add_parser("score", help="使用独立参考答案离线判分行为评测结果")
    for step in (generation, scoring):
        step.add_argument("--db", type=Path, required=True)
        step.add_argument("--catalog", type=Path, required=True)
        step.add_argument("--snapshot", type=Path, required=True)
    generation.add_argument("--questions", type=Path, required=True)
    generation.add_argument("--split", choices=("dev", "test"))
    generation.add_argument("--dataset")
    generation.add_argument("--max-steps", type=int, default=6)
    generation.add_argument("--repairs", type=int, default=2)
    generation.add_argument("--query-timeout", type=float, default=DEFAULT_QUERY_TIMEOUT)
    generation.add_argument("--request-timeout", type=float, default=DEFAULT_REQUEST_TIMEOUT)
    generation.add_argument("--request-delay", type=float, default=0.0)
    generation.add_argument("--max-retries", type=int, default=0)
    generation.add_argument("--rate-limit-retries", type=int, default=0)
    generation.add_argument("--rate-limit-wait", type=float, default=20.0)
    temperature = generation.add_mutually_exclusive_group()
    temperature.add_argument("--temperature", type=float, default=0.0)
    temperature.add_argument("--provider-default-temperature", action="store_true")
    thinking = generation.add_mutually_exclusive_group()
    thinking.add_argument("--disable-thinking", action="store_true")
    thinking.add_argument("--reasoning-effort", choices=REASONING_EFFORTS, default=None)

    scoring.add_argument("--references", type=Path, required=True)
    scoring.add_argument("--report", type=Path, required=True)

    args = parser.parse_args()
    try:
        catalog = Catalog.load(args.catalog)
        result = generate_snapshot(args, catalog) if args.step == "generate" else score_snapshot(args, catalog)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
