"""Run bounded repairs on frozen first-pass SQL and score the paired outcomes offline."""

import argparse
import hashlib
import json
import math
import os
import sqlite3
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from time import sleep

from openai import OpenAI

from .catalog import Catalog
from .eval import (
    DEFAULT_QUERY_TIMEOUT, DEFAULT_REQUEST_TIMEOUT, database_hash, expected_result, file_hash, load_snapshot,
    read_references, score_sql, write_line,
)
from .eval_inputs import comma_separated, read_jsonl, select_answerable, validate_choices
from .model import Attempt, ModelCall, ModelError, REASONING_EFFORTS, SYSTEM_PROMPT, openai_generator
from .semantic_diagnostics import diagnose_sql
from .sqlite_query import QueryError, SQLiteQuery


EXEC = "c_plus_exec"
SEM = "c_plus_sem"
RECHECK = "equal_budget_recheck"
MODES = (EXEC, SEM, RECHECK)
FORMAT_VERSION = 1
MAX_REPAIRS = 2
RECHECK_INSTRUCTION = "请根据原问题和业务口径仔细复核上一次 SQL，返回复核后的结果。"


def _frozen_source(args):
    fingerprints = {
        "database_sha256": database_hash(args.db),
        "catalog_sha256": file_hash(args.catalog),
        "first_pass_sha256": file_hash(args.first_pass),
    }
    manifest, attempts = load_snapshot(args.first_pass)
    if any(manifest.get(key) != fingerprints[key] for key in ("database_sha256", "catalog_sha256")):
        raise ValueError("数据库或语义目录与首次输出快照不一致。")
    return manifest, attempts, fingerprints


def _same_source(args, fingerprints: dict) -> None:
    if (
        fingerprints["database_sha256"] != database_hash(args.db)
        or fingerprints["catalog_sha256"] != file_hash(args.catalog)
        or fingerprints["first_pass_sha256"] != file_hash(args.first_pass)
    ):
        raise ValueError("运行期间数据库、语义目录或首次输出快照发生变化。")


def _assess(attempt: dict, executor: SQLiteQuery, catalog: Catalog, question: str, *, semantic: bool) -> dict:
    draft = attempt["draft"]
    result = {**attempt, "execution_error": None, "diagnostic": None}
    if not draft or draft["action"] != "sql":
        return {**result, "execution_status": "clarification" if draft else "model_error"}
    try:
        query_result = executor.execute(draft["sql"])
    except QueryError as error:
        return {**result, "execution_status": "execution_error", "execution_error": str(error)}
    if query_result["truncated"]:
        return {**result, "execution_status": "truncated"}
    if semantic:
        result["diagnostic"] = asdict(diagnose_sql(draft["sql"], catalog, question=question))
    return {**result, "execution_status": "executed"}


def _sql(attempt: dict) -> str | None:
    draft = attempt["draft"]
    return draft["sql"] if draft and draft["action"] == "sql" else None


def _diagnostic_status(attempt: dict) -> str | None:
    return (attempt["diagnostic"] or {}).get("status")


def _feedback(attempt: dict) -> str | None:
    if attempt["execution_error"] is not None:
        return attempt["execution_error"]
    if _diagnostic_status(attempt) == "violation":
        return "\n".join(
            f'{finding["message"]} [{finding["evidence"]}]'
            for finding in attempt["diagnostic"]["findings"]
        )
    return None


def _mode_attempts(mode: str, first: dict, repairs: int, ask, assess) -> list[dict]:
    if mode == RECHECK:
        history: list[Attempt] = [{"sql": _sql(first), "error": None}]
        return [first, assess(ask(history, RECHECK_INSTRUCTION), semantic=True)]
    if mode == EXEC:
        first = {**first, "diagnostic": None}
    attempts = [first]
    history = []
    for _ in range(repairs):
        current = attempts[-1]
        feedback = _feedback(current)
        if feedback is None:
            break
        history.append({"sql": _sql(current), "error": feedback})
        attempts.append(assess(ask(history, None), semantic=mode == SEM))
    return attempts


def generate_snapshot(args, catalog: Catalog) -> dict:
    modes = validate_choices(args.modes, MODES, "modes")
    if not 0 <= args.repairs <= MAX_REPAIRS:
        raise ValueError(f"repairs 须为 0 到 {MAX_REPAIRS} 之间的整数。")
    frozen, first_attempts, fingerprints = _frozen_source(args)
    if args.source_group not in frozen["groups"]:
        raise ValueError("source-group 不在首次输出快照中。")
    questions_sha256 = file_hash(args.questions)
    cases = select_answerable(args.questions, frozen.get("split"), frozen.get("dataset"))
    questions = {identifier: case["question"] for identifier, case in cases.items()}
    if questions != frozen["questions"]:
        raise ValueError("题目 ID 或题干与首次输出快照不一致。")
    context = frozen.get("contexts", {}).get(args.source_group)
    if context is None:
        context = catalog.business_context()
    temperature = args.temperature if args.temperature is not None else frozen.get("temperature", 0.0)
    if args.provider_default_temperature:
        temperature = None
    if temperature is not None and (not math.isfinite(temperature) or not 0 <= temperature <= 2):
        raise ValueError("temperature 须为 0 到 2 之间的有限数值。")
    model = frozen["model"]
    disable_thinking = frozen.get("thinking") == "disabled"
    reasoning_effort = frozen.get("reasoning_effort")
    if disable_thinking and reasoning_effort is not None:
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
    executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
    manifest = {
        "type": "manifest", "version": FORMAT_VERSION, **fingerprints,
        "questions_sha256": questions_sha256, "questions": questions, "modes": list(modes),
        "source_group": args.source_group, "split": frozen.get("split"), "dataset": frozen.get("dataset"),
        "model": model, "temperature": temperature, "thinking": frozen.get("thinking", "provider_default"),
        "reasoning_effort": reasoning_effort,
        "system_prompt": SYSTEM_PROMPT, "context": context, "recheck_instruction": RECHECK_INSTRUCTION,
        "repairs": args.repairs, "query_timeout_seconds": args.query_timeout,
    }
    with ExitStack() as stack:
        target = stack.enter_context(args.snapshot.open("x", encoding="utf-8", buffering=1))
        write_line(target, manifest)
        calls: list[ModelCall] = []
        generator = None
        sent = 0

        def ask(question: str, history: list[Attempt], instruction: str | None) -> dict:
            nonlocal generator, sent
            if generator is None:
                base_url, api_key = os.environ.get("LLM_BASE_URL"), os.environ.get("LLM_API_KEY")
                if not (base_url and api_key):
                    raise ValueError("请设置 LLM_BASE_URL 和 LLM_API_KEY。")
                if os.environ.get("LLM_MODEL_NAME", model) != model:
                    raise ValueError("LLM_MODEL_NAME 须与首次输出快照的模型一致。")
                client = stack.enter_context(
                    OpenAI(base_url=base_url, api_key=api_key, max_retries=max_retries, timeout=request_timeout)
                )
                generator = openai_generator(
                    client, model, temperature=temperature, disable_thinking=disable_thinking,
                    reasoning_effort=reasoning_effort, rate_limit_retries=rate_limit_retries,
                    rate_limit_wait=rate_limit_wait, record_call=calls.append,
                )
            if request_delay > 0 and sent > 0:
                sleep(request_delay)
            sent += 1
            calls.clear()
            draft, error = None, None
            try:
                draft = generator(question, context, None, attempts=history, instruction=instruction)
            except ModelError as failure:
                error = str(failure)
            return {"draft": draft, "error": error, "call": calls[0]}

        extra_calls = rows = 0
        semantic = SEM in modes or RECHECK in modes
        triggered_subset = []
        for frozen_attempt in first_attempts:
            if frozen_attempt["group"] != args.source_group:
                continue
            identifier = frozen_attempt["id"]
            question = questions[identifier]

            def assess(attempt: dict, *, semantic: bool) -> dict:
                return _assess(attempt, executor, catalog, question, semantic=semantic)

            first = assess(
                {key: frozen_attempt[key] for key in ("draft", "error", "call")}, semantic=semantic,
            )
            eligible = _diagnostic_status(first) == "violation"
            if eligible:
                triggered_subset.append(identifier)
            for mode in modes:
                if mode == RECHECK and not eligible:
                    continue
                attempts = _mode_attempts(
                    mode, first, args.repairs,
                    lambda history, instruction: ask(question, history, instruction), assess,
                )
                undecidable = next((
                    attempt["diagnostic"]["undecidable_reason"] for attempt in attempts
                    if _diagnostic_status(attempt) == "undecidable"
                ), None)
                write_line(target, {
                    "type": "repair", "id": identifier, "mode": mode, "attempts": attempts,
                    "initial_sql": _sql(attempts[0]), "final_sql": _sql(attempts[-1]),
                    "initial_diagnostic_status": _diagnostic_status(attempts[0]),
                    "final_diagnostic_status": _diagnostic_status(attempts[-1]),
                    "undecidable": undecidable is not None, "undecidable_reason": undecidable,
                    "extra_calls": len(attempts) - 1,
                })
                rows += 1
                extra_calls += len(attempts) - 1
        _same_source(args, fingerprints)
        if file_hash(args.questions) != questions_sha256:
            raise ValueError("修正期间题库发生变化。")
        target.flush()
        write_line(target, {
            "type": "complete", "triggered_subset": triggered_subset,
            "content_sha256": file_hash(args.snapshot),
        })
    return {"snapshot": str(args.snapshot.resolve()), "questions": len(questions), "rows": rows,
            "extra_calls": extra_calls, "triggered_subset": triggered_subset}


def _load_repair_snapshot(path: Path, frozen: dict, first_attempts: list[dict], fingerprints: dict):
    rows = list(read_jsonl(path))
    if (
        len(rows) < 2 or rows[0].get("type") != "manifest" or rows[-1].get("type") != "complete"
        or rows[0].get("version") != FORMAT_VERSION
    ):
        raise ValueError("修正快照未完成或版本不受支持。")
    manifest, repairs, footer = rows[0], rows[1:-1], rows[-1]
    digest = hashlib.sha256()
    # Hash the exact bytes preceding the completion row, including line endings.
    with path.open("rb") as source:
        previous = next(source)
        for line in source:
            digest.update(previous)
            previous = line
    if footer.get("content_sha256") != digest.hexdigest():
        raise ValueError("修正快照的内容指纹不匹配。")
    if (
        any(manifest.get(key) != value for key, value in fingerprints.items())
        or manifest.get("questions") != frozen["questions"]
        or manifest.get("source_group") not in frozen["groups"]
    ):
        raise ValueError("修正快照与首次输出快照、数据库或语义目录不一致。")
    modes = validate_choices(manifest.get("modes"), MODES, "modes")
    eligible = footer.get("triggered_subset")
    if (
        not isinstance(eligible, list)
        or any(identifier not in frozen["questions"] for identifier in eligible)
        or len(eligible) != len(set(eligible))
    ):
        raise ValueError("修正快照的语义触发子集无效。")
    limit = manifest.get("repairs")
    if type(limit) is not int or not 0 <= limit <= MAX_REPAIRS:
        raise ValueError("修正快照的修正预算无效。")
    expected_keys = {
        (identifier, mode) for identifier in frozen["questions"] for mode in modes
        if mode != RECHECK or identifier in eligible
    }
    if (
        expected_keys != {(row.get("id"), row.get("mode")) for row in repairs}
        or len(expected_keys) != len(repairs)
        or any(row.get("type") != "repair" for row in repairs)
    ):
        raise ValueError("修正快照的题目或模式缺失、重复或不匹配。")
    first = {
        row["id"]: row for row in first_attempts if row["group"] == manifest["source_group"]
    }
    for row in repairs:
        identifier, mode, attempts = row["id"], row["mode"], row.get("attempts")
        budget = 1 if mode == RECHECK else limit
        if (
            not isinstance(attempts, list) or not 1 <= len(attempts) <= budget + 1
            or row.get("extra_calls") != len(attempts) - 1
            or (mode == RECHECK and len(attempts) != 2)
            or any(attempts[0].get(key) != first[identifier][key] for key in ("draft", "error", "call"))
            or _sql(attempts[0]) != row.get("initial_sql") or _sql(attempts[-1]) != row.get("final_sql")
            or (mode in (SEM, RECHECK) and
                (_diagnostic_status(attempts[0]) == "violation") != (identifier in eligible))
        ):
            raise ValueError("修正快照的首次尝试、语义触发或模型调用数不一致。")
    return manifest, repairs, eligible


def _score_attempt(attempt: dict, executor: SQLiteQuery, expected: dict, reference) -> dict:
    if sql := _sql(attempt):
        return score_sql(executor, sql, expected, reference)
    return {
        "outcome": "clarification" if attempt["draft"] else "model_error",
        "error": attempt["error"], "result": None,
    }


def _summarize(rows: list[dict], *, boundary: bool = False) -> dict:
    outcomes = [row["boundary"] if boundary else row for row in rows]
    initial = [row["initial"]["outcome"] == "correct" for row in outcomes]
    final = [row["final"]["outcome"] == "correct" for row in outcomes]
    calls = [attempt["call"] for row in rows for attempt in row["attempts"][1:]]
    tokens = {}
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        reported = [call[key] for call in calls if call[key] is not None]
        tokens[f"extra_{key}"] = sum(reported) if len(reported) == len(calls) else None
    return {
        "questions": len(rows), "initial_correct": sum(initial), "final_correct": sum(final),
        "execution_accuracy": sum(final) / len(rows) if rows else None,
        "triggered_count": sum(row["extra_calls"] > 0 for row in rows),
        "fixed": sum(not before and after for before, after in zip(initial, final, strict=True)),
        "regressed": sum(before and not after for before, after in zip(initial, final, strict=True)),
        "false_positives": sum(
            before and row["extra_calls"] > 0 for before, row in zip(initial, rows, strict=True)
        ),
        "undecidable_count": sum(row["undecidable"] for row in rows),
        "extra_calls": len(calls), **tokens, "extra_elapsed_ms": sum(call["elapsed_ms"] for call in calls),
    }


def _paired(rows: list[dict], eligible: list[str], *, boundary: bool = False) -> dict:
    selected = {
        (row["id"], row["mode"]): row["boundary"] if boundary else row for row in rows
        if not boundary or row["boundary"] is not None
    }
    pairs = []
    for identifier in eligible:
        sem, recheck = selected.get((identifier, SEM)), selected.get((identifier, RECHECK))
        if sem is not None and recheck is not None:
            pairs.append({
                "id": identifier, "initial": sem["initial"]["outcome"],
                "c_plus_sem_first_repair": sem["first_repair"]["outcome"] if sem["first_repair"] else None,
                "c_plus_sem_final": sem["final"]["outcome"],
                "equal_budget_recheck": recheck["final"]["outcome"],
            })
    comparisons = {}
    for metric in ("c_plus_sem_first_repair", "c_plus_sem_final"):
        compared = [row for row in pairs if row[metric] is not None]
        semantic = [row[metric] == "correct" for row in compared]
        recheck = [row["equal_budget_recheck"] == "correct" for row in compared]
        comparisons[metric] = {
            "questions": len(compared), "c_plus_sem_correct": sum(semantic), "equal_budget_correct": sum(recheck),
            "c_plus_sem_only_correct": sum(a and not b for a, b in zip(semantic, recheck, strict=True)),
            "equal_budget_only_correct": sum(b and not a for a, b in zip(semantic, recheck, strict=True)),
        }
    return {"pairs": pairs, "comparisons": comparisons}


def score_snapshot(args, catalog: Catalog) -> dict:
    frozen, first_attempts, fingerprints = _frozen_source(args)
    repair_hash, references_hash = file_hash(args.repair_snapshot), file_hash(args.references)
    manifest, repairs, eligible = _load_repair_snapshot(args.repair_snapshot, frozen, first_attempts, fingerprints)
    executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
    references = read_references(args.references, {row["id"] for row in repairs})
    expected = {
        identifier: expected_result(executor, identifier, reference)
        for identifier, reference in references.items()
    }
    boundary_executor = boundary_hash = None
    boundary_expected = {}
    if args.boundary_db is not None:
        boundary_hash = database_hash(args.boundary_db)
        if boundary_hash == fingerprints["database_sha256"]:
            raise ValueError("边界库须与首次生成使用的数据库快照分开。")
        boundary_executor = SQLiteQuery(args.boundary_db, catalog, timeout_seconds=args.query_timeout)
        boundary_expected = {
            identifier: expected_result(boundary_executor, identifier, reference)
            for identifier, reference in references.items() if reference.boundary_check
        }
    scores = []
    real_cache, boundary_cache = {}, {}
    for row in repairs:
        identifier = row["id"]
        reference = references[identifier]

        def score(current_executor: SQLiteQuery, target: dict, cache: dict) -> dict:
            outcomes = []
            for attempt in row["attempts"]:
                sql = _sql(attempt)
                key = (identifier, sql)
                if sql is not None and key in cache:
                    outcomes.append(cache[key])
                else:
                    outcome = _score_attempt(attempt, current_executor, target, reference)
                    outcomes.append(outcome)
                    if sql is not None:
                        cache[key] = outcome
            return {"initial": outcomes[0], "final": outcomes[-1],
                    "first_repair": outcomes[1] if len(outcomes) > 1 else None}

        boundary = None
        if boundary_executor is not None and identifier in boundary_expected:
            boundary = score(boundary_executor, boundary_expected[identifier], boundary_cache)
        scores.append({**row, **score(executor, expected[identifier], real_cache), "boundary": boundary})

    summary, boundary_summary = {}, {}
    for mode in manifest["modes"]:
        rows = [row for row in scores if row["mode"] == mode]
        summary[mode] = _summarize(rows)
        if boundary_executor is not None:
            boundary_summary[mode] = _summarize([row for row in rows if row["boundary"] is not None], boundary=True)
    _same_source(args, fingerprints)
    if file_hash(args.repair_snapshot) != repair_hash or file_hash(args.references) != references_hash:
        raise ValueError("判分期间修正快照或参考答案发生变化。")
    if boundary_hash is not None and database_hash(args.boundary_db) != boundary_hash:
        raise ValueError("判分期间边界数据库发生变化。")
    report = {
        **fingerprints, "repair_snapshot_sha256": repair_hash, "references_sha256": references_hash,
        "boundary_database_sha256": boundary_hash, "source_group": manifest["source_group"],
        "split": manifest.get("split"), "dataset": manifest.get("dataset"),
        "query_timeout_seconds": args.query_timeout, "summary": summary,
        "boundary_summary": boundary_summary if boundary_executor is not None else None,
        "triggered_subset": {
            "ids": eligible, "real": _paired(scores, eligible),
            "boundary": _paired(scores, eligible, boundary=True) if boundary_executor is not None else None,
        },
        "scores": scores,
    }
    with args.report.open("x", encoding="utf-8") as target:
        write_line(target, report)
    return {"report": str(args.report.resolve()), "summary": summary, "boundary_summary": report["boundary_summary"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    generation = steps.add_parser("generate", help="复用首次输出并保存有限修正结果")
    scoring = steps.add_parser("score", help="使用独立参考 SQL 进行配对判分")
    for step in (generation, scoring):
        for name in ("db", "catalog", "first-pass"):
            step.add_argument(f"--{name}", type=Path, required=True)
        step.add_argument("--query-timeout", type=float, default=DEFAULT_QUERY_TIMEOUT)
    generation.add_argument("--questions", type=Path, required=True)
    generation.add_argument("--snapshot", type=Path, required=True)
    generation.add_argument("--source-group", default="C")
    generation.add_argument("--modes", type=comma_separated, default=MODES)
    generation.add_argument("--repairs", type=int, default=MAX_REPAIRS)
    temperature = generation.add_mutually_exclusive_group()
    temperature.add_argument("--temperature", type=float)
    temperature.add_argument("--provider-default-temperature", action="store_true")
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
    for name in ("repair-snapshot", "references", "report"):
        scoring.add_argument(f"--{name}", type=Path, required=True)
    scoring.add_argument("--boundary-db", type=Path)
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
