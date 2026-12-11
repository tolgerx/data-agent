"""Generate first-pass A/B/C snapshots and score them against isolated references."""

import argparse
import hashlib
import json
import math
import os
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from time import sleep

from openai import OpenAI

from .catalog import Catalog
from .eval_context import ABLATIONS, GROUPS, build_contexts
from .eval_inputs import comma_separated, load_cases, read_jsonl, select_answerable, validate_choices
from .eval_results import equivalent
from .model import REASONING_EFFORTS, SYSTEM_PROMPT, ModelCall, ModelError, openai_generator
from .sqlite_query import QueryError, QueryResult, SQLiteQuery


FORMAT_VERSION = 1
DEFAULT_TOLERANCE = 1e-8
DEFAULT_QUERY_TIMEOUT = 10.0
DEFAULT_REQUEST_TIMEOUT = 60.0
AVAILABLE_GROUPS = (*GROUPS, *ABLATIONS)


@dataclass(frozen=True)
class ReferenceQuery:
    sql: str
    ordered: bool
    abs_tolerance: float
    boundary_check: bool


def file_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def database_hash(path: Path) -> str:
    database = path.resolve()
    wal = database.with_name(database.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("评测需要独立的 SQLite 快照，请先将 WAL 内容写入数据库快照。")
    return file_hash(database)


def write_line(target, row: dict) -> None:
    target.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def generate_snapshot(args, catalog: Catalog) -> dict:
    groups = validate_choices(getattr(args, "groups", GROUPS), AVAILABLE_GROUPS, "groups")
    database_sha256 = database_hash(args.db)
    catalog_sha256 = file_hash(args.catalog)
    cases = select_answerable(args.questions, args.split, args.dataset)
    questions = {identifier: row["question"] for identifier, row in cases.items()}
    contexts = build_contexts(args.db, catalog, groups)
    base_url = os.environ.get("LLM_BASE_URL")
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL_NAME")
    if not (base_url and api_key and model):
        raise ValueError("请设置 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL_NAME。")
    temperature = None if args.provider_default_temperature else args.temperature
    if temperature is not None and (not math.isfinite(temperature) or not 0 <= temperature <= 2):
        raise ValueError("temperature 须为 0 到 2 之间的有限数值。")
    reasoning_effort = getattr(args, "reasoning_effort", None)
    if args.disable_thinking and reasoning_effort is not None:
        raise ValueError("disable_thinking 与 reasoning_effort 不能同时启用。")
    if reasoning_effort is not None and reasoning_effort not in REASONING_EFFORTS:
        raise ValueError(f"reasoning_effort 须为 {', '.join(REASONING_EFFORTS)} 之一。")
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

    manifest = {
        "type": "manifest",
        "version": FORMAT_VERSION,
        "database_sha256": database_sha256,
        "catalog_sha256": catalog_sha256,
        "catalog_version": catalog.version,
        "sqlite_version": sqlite3.sqlite_version,
        "model": model,
        "temperature": temperature,
        "thinking": "disabled" if args.disable_thinking else "provider_default",
        "reasoning_effort": reasoning_effort,
        "system_prompt": SYSTEM_PROMPT,
        "contexts": contexts,
        "groups": list(groups),
        "questions": questions,
        "split": next(iter(cases.values())).get("split"),
        "dataset": next(iter(cases.values())).get("database"),
        "question_tags": {identifier: row.get("tags", []) for identifier, row in cases.items()},
    }
    with (
        args.snapshot.open("x", encoding="utf-8", buffering=1) as target,
        OpenAI(base_url=base_url, api_key=api_key, max_retries=max_retries, timeout=request_timeout) as client,
    ):
        write_line(target, manifest)
        calls: list[ModelCall] = []
        generate = openai_generator(
            client, model, temperature=temperature, disable_thinking=args.disable_thinking,
            reasoning_effort=reasoning_effort, rate_limit_retries=rate_limit_retries,
            rate_limit_wait=rate_limit_wait, record_call=calls.append,
        )
        sent = 0
        for identifier, question in questions.items():
            for group in groups:
                if request_delay > 0 and sent > 0:
                    sleep(request_delay)
                sent += 1
                calls.clear()
                draft, error = None, None
                try:
                    draft = generate(question, contexts[group], None)
                except ModelError as failure:
                    error = str(failure)
                write_line(target, {
                    "type": "attempt",
                    "id": identifier,
                    "group": group,
                    "draft": draft,
                    "error": error,
                    "call": calls[0],
                })
        if database_hash(args.db) != database_sha256 or file_hash(args.catalog) != catalog_sha256:
            raise ValueError("生成期间数据库或语义目录发生变化，首次输出快照未完成。")
        write_line(target, {"type": "complete"})
    return {
        "snapshot": str(args.snapshot.resolve()),
        "questions": len(questions),
        "attempts": len(questions) * len(groups),
    }


def load_snapshot(path: Path):
    rows = list(read_jsonl(path))
    if (
        len(rows) < 3
        or rows[0].get("type") != "manifest"
        or rows[0].get("version") != FORMAT_VERSION
        or rows[-1].get("type") != "complete"
        or not isinstance(rows[0].get("questions"), dict)
        or not rows[0]["questions"]
    ):
        raise ValueError("首次输出快照未完成或版本不受支持。")
    manifest, attempts = rows[0], rows[1:-1]
    groups = validate_choices(manifest.get("groups", GROUPS), AVAILABLE_GROUPS, "groups")
    manifest["groups"] = list(groups)
    keys = {(identifier, group) for identifier in manifest["questions"] for group in groups}
    actual_keys = {(row.get("id"), row.get("group")) for row in attempts}
    if (
        keys != actual_keys
        or len(attempts) != len(keys)
        or any(row.get("type") != "attempt" for row in attempts)
    ):
        raise ValueError("首次输出快照的题目或实验组缺失、重复或不匹配。")
    return manifest, attempts


def read_references(path: Path, identifiers) -> dict[str, ReferenceQuery]:
    cases = load_cases(path)
    if missing := identifiers - cases.keys():
        raise ValueError(f"缺少参考答案：{', '.join(sorted(missing))}。")
    references = {}
    for identifier in identifiers:
        case = cases[identifier]
        sql = case.get("reference_sql")
        ordered = case.get("ordered")
        tolerance = case.get("abs_tolerance", DEFAULT_TOLERANCE)
        boundary_check = case.get("boundary_check", False)
        if case.get("expected_behavior", "execute") != "execute" or not isinstance(sql, str) or not sql.strip():
            raise ValueError(f"可回答题 {identifier} 须提供参考 SQL，且 expected_behavior 须为 execute。")
        if (
            not isinstance(ordered, bool)
            or type(tolerance) not in (int, float)
            or (isinstance(tolerance, float) and not math.isfinite(tolerance))
            or tolerance < 0
            or not isinstance(boundary_check, bool)
        ):
            raise ValueError(f"{identifier} 的 ordered、abs_tolerance 或 boundary_check 无效。")
        references[identifier] = ReferenceQuery(sql, ordered, tolerance, boundary_check)
    return references


def expected_result(executor: SQLiteQuery, identifier: str, reference: ReferenceQuery) -> QueryResult:
    try:
        result = executor.execute(reference.sql)
    except QueryError as error:
        raise ValueError(f"{identifier} 的参考 SQL 执行失败：{error}") from error
    if result["truncated"]:
        raise ValueError(f"{identifier} 的参考结果被截断，无法判分。")
    return result


def score_sql(
    executor: SQLiteQuery, sql: str, expected: QueryResult, reference: ReferenceQuery
) -> dict:
    try:
        result = executor.execute(sql)
    except QueryError as error:
        return {"outcome": "execution_error", "error": str(error), "result": None}
    if result["truncated"]:
        return {"outcome": "truncated", "error": None, "result": result}
    matches = equivalent(
        result, expected, ordered=reference.ordered, abs_tolerance=reference.abs_tolerance
    )
    return {"outcome": "correct" if matches else "wrong_result", "error": None, "result": result}


def score_snapshot(args, catalog: Catalog) -> dict:
    snapshot_sha256 = file_hash(args.snapshot)
    references_sha256 = file_hash(args.references)
    manifest, attempts = load_snapshot(args.snapshot)
    if (
        database_hash(args.db) != manifest["database_sha256"]
        or file_hash(args.catalog) != manifest["catalog_sha256"]
    ):
        raise ValueError("数据库或语义目录与首次输出快照不一致。")
    references = read_references(args.references, manifest["questions"].keys())
    executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
    expected = {
        identifier: expected_result(executor, identifier, reference)
        for identifier, reference in references.items()
    }
    boundary_references = {
        identifier: reference for identifier, reference in references.items() if reference.boundary_check
    }
    boundary_executor, boundary_hash = None, None
    boundary_expected = {}
    if boundary_references:
        if args.boundary_db is None:
            raise ValueError("存在 boundary_check 为真的参考答案，请通过 --boundary-db 指定边界库。")
        boundary_hash = database_hash(args.boundary_db)
        if boundary_hash == manifest["database_sha256"]:
            raise ValueError("边界库须与首次生成使用的数据库快照分开。")
        boundary_executor = SQLiteQuery(args.boundary_db, catalog, timeout_seconds=args.query_timeout)
        boundary_expected = {
            identifier: expected_result(boundary_executor, identifier, reference)
            for identifier, reference in boundary_references.items()
        }

    scores = []
    for row in attempts:
        identifier = row["id"]
        reference = references[identifier]
        draft = row["draft"]
        score = {"outcome": "model_error", "error": row["error"], "result": None}
        boundary_score = {"outcome": "not_attempted"} if reference.boundary_check else None
        if draft and draft["action"] == "sql":
            score = score_sql(executor, draft["sql"], expected[identifier], reference)
            if boundary_executor is not None and reference.boundary_check:
                boundary_score = score_sql(
                    boundary_executor, draft["sql"], boundary_expected[identifier], reference
                )
        elif draft:
            score["outcome"] = "clarification"
        scores.append({
            "id": identifier,
            "group": row["group"],
            **score,
            "boundary_check": boundary_score,
        })

    summary = {}
    for group in manifest["groups"]:
        counts = Counter(row["outcome"] for row in scores if row["group"] == group)
        calls = [row["call"] for row in attempts if row["group"] == group]
        tokens = [call["total_tokens"] for call in calls if call["total_tokens"] is not None]
        count = len(references)
        executed = counts["correct"] + counts["wrong_result"] + counts["truncated"]
        boundary_counts = Counter(
            row["boundary_check"]["outcome"]
            for row in scores
            if row["group"] == group and row["boundary_check"] is not None
        )
        summary[group] = {
            "questions": count,
            "correct": counts["correct"],
            "execution_accuracy": counts["correct"] / count,
            "sql_execution_rate": executed / count,
            "outcomes": dict(counts),
            "model_calls": len(calls),
            "calls_reporting_total_tokens": len(tokens),
            "reported_total_tokens": sum(tokens) if tokens else None,
            "model_elapsed_ms": sum(call["elapsed_ms"] for call in calls),
            "boundary_outcomes": dict(boundary_counts),
        }
    if (
        database_hash(args.db) != manifest["database_sha256"]
        or file_hash(args.catalog) != manifest["catalog_sha256"]
    ):
        raise ValueError("判分期间数据库或语义目录发生变化。")
    if file_hash(args.snapshot) != snapshot_sha256 or file_hash(args.references) != references_sha256:
        raise ValueError("判分期间首次输出或参考答案发生变化。")
    if boundary_hash is not None and database_hash(args.boundary_db) != boundary_hash:
        raise ValueError("判分期间边界数据库发生变化。")
    report = {
        "snapshot": str(args.snapshot.resolve()),
        "snapshot_sha256": snapshot_sha256,
        "references": str(args.references.resolve()),
        "references_sha256": references_sha256,
        "split": manifest.get("split"),
        "dataset": manifest.get("dataset"),
        "query_timeout_seconds": args.query_timeout,
        "boundary_database_sha256": boundary_hash,
        "summary": summary,
        "boundary_reference_results": boundary_expected,
        "reference_results": {
            identifier: {
                "result": expected[identifier],
                "ordered": reference.ordered,
                "abs_tolerance": reference.abs_tolerance,
            }
            for identifier, reference in references.items()
        },
        "scores": scores,
    }
    with args.report.open("x", encoding="utf-8") as target:
        write_line(target, report)
    return {"report": str(args.report.resolve()), "summary": summary}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    generation = steps.add_parser("generate", help="保存 A/B/C 的首次模型输出")
    scoring = steps.add_parser("score", help="使用本地参考 SQL 判分")
    for step in (generation, scoring):
        step.add_argument("--db", type=Path, required=True)
        step.add_argument("--catalog", type=Path, required=True)
        step.add_argument("--snapshot", type=Path, required=True)
    generation.add_argument("--questions", type=Path, required=True, help="按实验契约编制的题目 JSONL")
    generation.add_argument("--split", choices=("dev", "test"))
    generation.add_argument("--dataset", help="题目 JSONL 中的 database 字段")
    generation.add_argument("--groups", type=comma_separated, default=GROUPS)
    temperature = generation.add_mutually_exclusive_group()
    temperature.add_argument("--temperature", type=float, default=0.0)
    temperature.add_argument("--provider-default-temperature", action="store_true")
    thinking = generation.add_mutually_exclusive_group()
    thinking.add_argument(
        "--disable-thinking", action="store_true", help="关闭支持 DeepSeek thinking 参数的模型推理模式"
    )
    thinking.add_argument(
        "--reasoning-effort", choices=REASONING_EFFORTS, default=None,
        help="控制支持 reasoning_effort 的模型推理强度（如 Gemini 4 推荐 low）",
    )
    generation.add_argument(
        "--request-timeout", type=float, default=DEFAULT_REQUEST_TIMEOUT,
        help=f"单次模型 API 请求超时秒数（默认 {DEFAULT_REQUEST_TIMEOUT:g} 秒）",
    )
    generation.add_argument(
        "--request-delay", type=float, default=0.0,
        help="相邻模型请求之间的间隔秒数（默认 0，适配免费层限速）",
    )
    generation.add_argument(
        "--max-retries", type=int, default=0,
        help="OpenAI 客户端内置重试次数（默认 0，适配 429 退避）",
    )
    generation.add_argument(
        "--rate-limit-retries", type=int, default=0,
        help="遇到 HTTP 429 限流时的冷却重试次数（默认 0）",
    )
    generation.add_argument(
        "--rate-limit-wait", type=float, default=20.0,
        help="遇到 HTTP 429 限流时的基础等待秒数，线性递增（默认 20 秒）",
    )
    scoring.add_argument(
        "--references", type=Path, required=True,
        help="按实验契约编制的独立参考答案 JSONL",
    )
    scoring.add_argument("--report", type=Path, required=True)
    scoring.add_argument("--boundary-db", type=Path, help="供标记了 boundary_check 的题目复核")
    scoring.add_argument(
        "--query-timeout", type=float, default=DEFAULT_QUERY_TIMEOUT,
        help=f"参考 SQL 与模型 SQL 共用的单条执行超时（默认 {DEFAULT_QUERY_TIMEOUT:g} 秒）",
    )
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
