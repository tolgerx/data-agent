"""Generate first-pass A/B/C snapshots and score them against isolated references."""

import argparse
import hashlib
import json
import math
import os
import sqlite3
from collections import Counter
from pathlib import Path

from openai import OpenAI

from .catalog import Catalog
from .eval_context import GROUPS, build_contexts
from .eval_results import equivalent
from .model import SYSTEM_PROMPT, ModelCall, ModelError, openai_generator
from .sqlite_query import QueryError, SQLiteQuery


FORMAT_VERSION = 1
DEFAULT_TOLERANCE = 1e-8


def read_jsonl(path: Path):
    with path.open(encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path} 第 {line_number} 行的 JSON 无效。") from error
            if not isinstance(row, dict):
                raise ValueError(f"{path} 第 {line_number} 行须为 JSON 对象。")
            yield row


def load_cases(path: Path, text_field: str) -> dict[str, dict]:
    cases = {}
    for row in read_jsonl(path):
        identifier = row.get("id")
        text = row.get(text_field)
        if not isinstance(identifier, str) or not identifier.strip() or identifier in cases:
            raise ValueError(f"{path} 包含空白或重复的题目 ID。")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{path} 中的 {identifier} 缺少有效的 {text_field}。")
        cases[identifier] = row
    if not cases:
        raise ValueError(f"{path} 没有评测题目。")
    return cases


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
    database_sha256 = database_hash(args.db)
    catalog_sha256 = file_hash(args.catalog)
    cases = load_cases(args.questions, "question")
    questions = {identifier: row["question"] for identifier, row in cases.items()}
    contexts = build_contexts(args.db, catalog)
    base_url = os.environ.get("LLM_BASE_URL")
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL_NAME")
    if not (base_url and api_key and model):
        raise ValueError("请设置 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL_NAME。")
    temperature = None if args.provider_default_temperature else args.temperature
    if temperature is not None and (not math.isfinite(temperature) or not 0 <= temperature <= 2):
        raise ValueError("temperature 须为 0 到 2 之间的有限数值。")

    manifest = {
        "type": "manifest",
        "version": FORMAT_VERSION,
        "database_sha256": database_sha256,
        "catalog_sha256": catalog_sha256,
        "catalog_version": catalog.version,
        "sqlite_version": sqlite3.sqlite_version,
        "model": model,
        "temperature": temperature,
        "system_prompt": SYSTEM_PROMPT,
        "contexts": contexts,
        "questions": questions,
    }
    with (
        args.snapshot.open("x", encoding="utf-8", buffering=1) as target,
        OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=30) as client,
    ):
        write_line(target, manifest)
        calls: list[ModelCall] = []
        generate = openai_generator(client, model, temperature=temperature, record_call=calls.append)
        for identifier, question in questions.items():
            for group in GROUPS:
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
        "attempts": len(questions) * len(GROUPS),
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
    keys = {(identifier, group) for identifier in manifest["questions"] for group in GROUPS}
    actual_keys = {(row.get("id"), row.get("group")) for row in attempts}
    if (
        keys != actual_keys
        or len(attempts) != len(keys)
        or any(row.get("type") != "attempt" for row in attempts)
    ):
        raise ValueError("首次输出快照的题目或实验组缺失、重复或不匹配。")
    return manifest, attempts


def score_snapshot(args, catalog: Catalog) -> dict:
    snapshot_sha256 = file_hash(args.snapshot)
    references_sha256 = file_hash(args.references)
    manifest, attempts = load_snapshot(args.snapshot)
    if (
        database_hash(args.db) != manifest["database_sha256"]
        or file_hash(args.catalog) != manifest["catalog_sha256"]
    ):
        raise ValueError("数据库或语义目录与首次输出快照不一致。")
    references = load_cases(args.references, "reference_sql")
    if references.keys() != manifest["questions"].keys():
        raise ValueError("参考答案的 ID 须与首次输出快照中的题目 ID 一致。")
    executor = SQLiteQuery(args.db, catalog)
    expected = {}
    for identifier, reference in references.items():
        ordered = reference.get("ordered")
        tolerance = reference.get("abs_tolerance", DEFAULT_TOLERANCE)
        if (
            not isinstance(ordered, bool)
            or type(tolerance) not in (int, float)
            or not math.isfinite(tolerance)
            or tolerance < 0
        ):
            raise ValueError(f"{identifier} 的 ordered 或 abs_tolerance 无效。")
        try:
            result = executor.execute(reference["reference_sql"])
        except QueryError as error:
            raise ValueError(f"{identifier} 的参考 SQL 执行失败：{error}") from error
        if result["truncated"]:
            raise ValueError(f"{identifier} 的参考结果被截断，无法判分。")
        expected[identifier] = (result, ordered, tolerance)

    scores = []
    for row in attempts:
        draft = row["draft"]
        result = None
        outcome, error = "model_error", row["error"]
        if draft and draft["action"] == "clarify":
            outcome = "clarification"
        elif draft:
            try:
                result = executor.execute(draft["sql"])
            except QueryError as failure:
                outcome, error = "execution_error", str(failure)
            else:
                reference, ordered, tolerance = expected[row["id"]]
                if result["truncated"]:
                    outcome = "truncated"
                else:
                    matches = equivalent(result, reference, ordered=ordered, abs_tolerance=tolerance)
                    outcome = "correct" if matches else "wrong_result"
        scores.append({
            "id": row["id"],
            "group": row["group"],
            "outcome": outcome,
            "error": error,
            "result": result,
        })

    summary = {}
    for group in GROUPS:
        counts = Counter(row["outcome"] for row in scores if row["group"] == group)
        calls = [row["call"] for row in attempts if row["group"] == group]
        tokens = [call["total_tokens"] for call in calls if call["total_tokens"] is not None]
        count = len(references)
        executed = counts["correct"] + counts["wrong_result"] + counts["truncated"]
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
        }
    if (
        database_hash(args.db) != manifest["database_sha256"]
        or file_hash(args.catalog) != manifest["catalog_sha256"]
    ):
        raise ValueError("判分期间数据库或语义目录发生变化。")
    if file_hash(args.snapshot) != snapshot_sha256 or file_hash(args.references) != references_sha256:
        raise ValueError("判分期间首次输出或参考答案发生变化。")
    report = {
        "snapshot": str(args.snapshot.resolve()),
        "snapshot_sha256": snapshot_sha256,
        "references": str(args.references.resolve()),
        "references_sha256": references_sha256,
        "summary": summary,
        "reference_results": {
            identifier: {"result": result, "ordered": ordered, "abs_tolerance": tolerance}
            for identifier, (result, ordered, tolerance) in expected.items()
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
    generation.add_argument("--questions", type=Path, required=True, help="JSONL，每行提供 id 和 question")
    temperature = generation.add_mutually_exclusive_group()
    temperature.add_argument("--temperature", type=float, default=0.0)
    temperature.add_argument("--provider-default-temperature", action="store_true")
    scoring.add_argument(
        "--references", type=Path, required=True,
        help="独立 JSONL，每行提供 id、reference_sql 和 ordered，可选 abs_tolerance",
    )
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
