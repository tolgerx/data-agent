"""Run end-to-end DataAgentOrchestrator showcase cases and persist trace artifacts."""

import argparse
import json
import math
import sys
from pathlib import Path

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.probe_llm import load_env_file, resolve_setting
from src.dataagent.agent import DataAgentOrchestrator, openai_agent_decider
from src.dataagent.catalog import Catalog
from src.dataagent.eval import DEFAULT_QUERY_TIMEOUT, DEFAULT_REQUEST_TIMEOUT, file_hash
from src.dataagent.eval_behavior import STATUS_TO_BEHAVIOR
from src.dataagent.eval_inputs import read_jsonl
from src.dataagent.model import REASONING_EFFORTS, ModelCall, openai_generator
from src.dataagent.semantic_index import SemanticIndex
from src.dataagent.sqlite_query import SQLiteQuery


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key-env", default="LLM_API_KEY")
    parser.add_argument("--model", default=None)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--max-steps", type=int, default=6)
    parser.add_argument("--repairs", type=int, default=2)
    parser.add_argument("--query-timeout", type=float, default=DEFAULT_QUERY_TIMEOUT)
    parser.add_argument("--request-timeout", type=float, default=DEFAULT_REQUEST_TIMEOUT)
    parser.add_argument("--max-retries", type=int, default=0)
    parser.add_argument("--rate-limit-retries", type=int, default=0)
    parser.add_argument("--rate-limit-wait", type=float, default=20.0)
    temperature = parser.add_mutually_exclusive_group()
    temperature.add_argument("--temperature", type=float, default=0.0)
    temperature.add_argument("--provider-default-temperature", action="store_true")
    thinking = parser.add_mutually_exclusive_group()
    thinking.add_argument("--disable-thinking", action="store_true")
    thinking.add_argument("--reasoning-effort", choices=REASONING_EFFORTS, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    env_values = load_env_file(args.env_file)
    base_url = args.base_url or resolve_setting("LLM_BASE_URL", env_values)
    api_key = resolve_setting(args.api_key_env, env_values)
    model = args.model or resolve_setting("LLM_MODEL_NAME", env_values)
    if not (base_url and api_key and model):
        raise SystemExit("缺少模型接口配置（LLM_BASE_URL / API_KEY / MODEL）。")

    temperature = None if args.provider_default_temperature else args.temperature
    if temperature is not None and (not math.isfinite(temperature) or not 0 <= temperature <= 2):
        raise SystemExit("temperature 须为 0 到 2 之间的有限数值。")

    catalog = Catalog.load(args.catalog)
    cases = list(read_jsonl(args.cases))
    if not cases:
        raise SystemExit("案例文件为空。")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
    semantic_index = SemanticIndex(catalog, args.db)

    decider_calls: list[ModelCall] = []
    sql_calls: list[ModelCall] = []
    case_summaries: list[dict] = []

    with OpenAI(base_url=base_url, api_key=api_key, max_retries=args.max_retries, timeout=args.request_timeout) as client:
        orchestrator = DataAgentOrchestrator(
            db_path=args.db,
            catalog=catalog,
            executor=executor,
            main_decider=openai_agent_decider(
                client,
                model,
                temperature=temperature,
                disable_thinking=args.disable_thinking,
                reasoning_effort=args.reasoning_effort,
                rate_limit_retries=args.rate_limit_retries,
                rate_limit_wait=args.rate_limit_wait,
                record_call=decider_calls.append,
            ),
            sql_generator=openai_generator(
                client,
                model,
                temperature=temperature,
                disable_thinking=args.disable_thinking,
                reasoning_effort=args.reasoning_effort,
                rate_limit_retries=args.rate_limit_retries,
                rate_limit_wait=args.rate_limit_wait,
                record_call=sql_calls.append,
            ),
            semantic_index=semantic_index,
            max_steps=args.max_steps,
            repairs=args.repairs,
            decider_calls=decider_calls,
            sql_calls=sql_calls,
        )

        for case in cases:
            case_id = case["id"]
            expected_behavior = case["expected_behavior"]
            min_subqueries = case.get("min_subqueries", 0)
            trace = orchestrator.run(case["question"])
            actual_behavior = STATUS_TO_BEHAVIOR.get(trace["status"], "failed")
            subruns = trace.get("subagent_runs", [])
            sql_executed = any(run.get("sql") is not None for run in subruns)
            diag_statuses = [
                (run.get("diagnostic") or {}).get("status")
                for run in subruns
                if run.get("diagnostic") is not None
            ]
            passed = (
                actual_behavior == expected_behavior
                and len(subruns) >= min_subqueries
                and not (expected_behavior == "reject" and sql_executed)
            )

            trace_payload = {
                "id": case_id,
                "type": case.get("type"),
                "expected_behavior": expected_behavior,
                "min_subqueries": min_subqueries,
                "model": model,
                **trace,
            }
            trace_file = args.output_dir / f"{case_id}.trace.json"
            trace_file.write_text(json.dumps(trace_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            case_summaries.append({
                "id": case_id,
                "type": case.get("type"),
                "expected_behavior": expected_behavior,
                "actual_behavior": actual_behavior,
                "passed": passed,
                "steps": len(trace.get("steps", [])),
                "subqueries": len(subruns),
                "min_subqueries": min_subqueries,
                "sql_executed": sql_executed,
                "diagnostic_statuses": diag_statuses,
                "total_model_calls": trace.get("total_model_calls", 0),
                "total_tokens": trace.get("total_tokens"),
                "elapsed_ms": trace.get("elapsed_ms", 0),
                "message": trace.get("message"),
                "trace_file": str(trace_file.resolve()),
            })

    token_vals = [row["total_tokens"] for row in case_summaries if row["total_tokens"] is not None]
    summary = {
        "cases_file": str(args.cases.resolve()),
        "cases_sha256": file_hash(args.cases),
        "model": model,
        "total_cases": len(case_summaries),
        "passed_cases": sum(row["passed"] for row in case_summaries),
        "sql_executed_on_reject": sum(
            row["sql_executed"] for row in case_summaries if row["expected_behavior"] == "reject"
        ),
        "total_model_calls": sum(row["total_model_calls"] for row in case_summaries),
        "total_tokens": sum(token_vals) if len(token_vals) == len(case_summaries) else None,
        "total_elapsed_ms": sum(row["elapsed_ms"] for row in case_summaries),
        "results": case_summaries,
    }
    summary_file = args.output_dir / "summary.json"
    summary_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"summary_file": str(summary_file.resolve()), **{k: v for k, v in summary.items() if k != "results"}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
