import argparse
import json
import math
import os
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic

from openai import OpenAI

from .agent import DataAgentOrchestrator, openai_agent_decider
from .runtime_v2 import DataAgentV2Orchestrator, resolve_runtime_version
from .catalog import Catalog
from .demo import DEMO_QUESTION, create_demo_database, demo_draft
from .model import REASONING_EFFORTS, Generator, ModelCall, openai_generator
from .semantic_index import SemanticIndex
from .sqlite_query import SQLiteQuery
from .workflow import build_query_graph


DEMO_CATALOG = Path(__file__).resolve().parents[2] / "configs" / "demo_catalog.json"


def run_query(
    run_dir: Path, database: Path, catalog: Catalog, question: str, generate: Generator, model: str
) -> int:
    graph = build_query_graph(catalog, SQLiteQuery(database, catalog), generate)
    started = monotonic()
    state = graph.invoke({"question": question})
    trace = {
        "question": question,
        "database": str(database.resolve()),
        "catalog_version": catalog.version,
        "model": model,
        "status": state["status"],
        "message": state.get("message"),
        "attempts": state["attempts"],
        "result": state.get("result"),
        "elapsed_ms": round((monotonic() - started) * 1000),
    }
    trace_path = run_dir / "trace.json"
    trace_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**trace, "trace_file": str(trace_path.resolve())}, ensure_ascii=False, indent=2))
    return int(state["status"] == "failed")


def main() -> int:
    parser = argparse.ArgumentParser(description="语义问数原型")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="用模拟订单和固定 SQL 离线验证查询流程")
    query = commands.add_parser("query", help="让配置的模型生成并执行 SQLite 查询")
    query.add_argument("--db", type=Path, required=True)
    query.add_argument("--catalog", type=Path, required=True)
    query.add_argument("--question", required=True)

    agent = commands.add_parser("agent", help="运行主/子智能体（ReAct 编排 + 语义检索 + 静态口径诊断）")
    agent.add_argument("--db", type=Path, required=True)
    agent.add_argument("--catalog", type=Path, required=True)
    agent.add_argument("--question", required=True)
    agent.add_argument("--max-steps", type=int, default=6)
    agent.add_argument("--repairs", type=int, default=2)
    agent.add_argument("--query-timeout", type=float, default=10.0)
    agent.add_argument("--request-timeout", type=float, default=60.0)
    temperature = agent.add_mutually_exclusive_group()
    temperature.add_argument("--temperature", type=float, default=0.0)
    temperature.add_argument("--provider-default-temperature", action="store_true")
    thinking = agent.add_mutually_exclusive_group()
    thinking.add_argument("--disable-thinking", action="store_true")
    thinking.add_argument("--reasoning-effort", choices=REASONING_EFFORTS, default=None)

    serve = commands.add_parser("serve", help="启动轻量交互式 Web 演示服务")
    serve.add_argument("--db", type=Path, default=Path("data/olist.sqlite"))
    serve.add_argument("--catalog", type=Path,
                       default=Path(os.environ.get("DATAAGENT_CATALOG_PATH", "configs/olist_catalog_v2.json")))
    for command in (serve, agent):
        command.add_argument("--runtime-version", choices=["auto", "v1", "v2"], default="auto")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()

    runs = Path("workspace/runs")
    try:
        catalog = Catalog.load(DEMO_CATALOG if args.command == "demo" else args.catalog)
        if args.command == "demo":
            runs.mkdir(parents=True, exist_ok=True)
            run_dir = Path(mkdtemp(prefix="demo-", dir=runs))
            database = run_dir / "orders.sqlite"
            create_demo_database(database)
            return run_query(run_dir, database, catalog, DEMO_QUESTION, demo_draft, "offline-demo")

        if args.command == "serve":
            if not args.db.is_file():
                parser.error("请提供现有的 SQLite 数据库文件。")
            import uvicorn
            from .server import create_app

            app = create_app(args.db, args.catalog, runtime_version=args.runtime_version)
            uvicorn.run(
                app,
                host=args.host,
                port=args.port,
                limit_concurrency=64,
                timeout_keep_alive=5,
                backlog=512,
            )
            return 0

        if not args.db.is_file() or not args.question.strip():
            parser.error("请提供现有的 SQLite 文件和非空问题。")
        base_url = os.environ.get("LLM_BASE_URL")
        api_key = os.environ.get("LLM_API_KEY")
        model = os.environ.get("LLM_MODEL_NAME")
        if not (base_url and api_key and model):
            parser.error("请设置 LLM_BASE_URL、LLM_API_KEY 和 LLM_MODEL_NAME 环境变量。")

        runs.mkdir(parents=True, exist_ok=True)
        if args.command == "query":
            run_dir = Path(mkdtemp(prefix="query-", dir=runs))
            with OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=30) as client:
                return run_query(
                    run_dir, args.db, catalog, args.question, openai_generator(client, model), model
                )

        temperature_value = None if args.provider_default_temperature else args.temperature
        if temperature_value is not None and (not math.isfinite(temperature_value) or not 0 <= temperature_value <= 2):
            raise ValueError("temperature 须为 0 到 2 之间的有限数值。")
        if not math.isfinite(args.request_timeout) or args.request_timeout <= 0:
            raise ValueError("request-timeout 须为大于 0 的有限数值。")

        run_dir = Path(mkdtemp(prefix="agent-", dir=runs))
        decider_calls: list[ModelCall] = []
        sql_calls: list[ModelCall] = []
        executor = SQLiteQuery(args.db, catalog, timeout_seconds=args.query_timeout)
        semantic_index = SemanticIndex(catalog, args.db)
        with OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=args.request_timeout) as client:
            runtime = resolve_runtime_version(catalog, args.runtime_version)
            orchestrator_cls = DataAgentV2Orchestrator if runtime == "v2" else DataAgentOrchestrator
            orchestrator = orchestrator_cls(
                db_path=args.db,
                catalog=catalog,
                executor=executor,
                main_decider=openai_agent_decider(
                    client,
                    model,
                    temperature=temperature_value,
                    disable_thinking=args.disable_thinking,
                    reasoning_effort=args.reasoning_effort,
                    record_call=decider_calls.append,
                ),
                sql_generator=openai_generator(
                    client,
                    model,
                    temperature=temperature_value,
                    disable_thinking=args.disable_thinking,
                    reasoning_effort=args.reasoning_effort,
                    record_call=sql_calls.append,
                ),
                semantic_index=semantic_index,
                max_steps=args.max_steps,
                repairs=args.repairs,
                decider_calls=decider_calls,
                sql_calls=sql_calls,
            )
            trace = orchestrator.run(args.question)
        full_trace = {
            **trace,
            "database": str(args.db.resolve()),
            "catalog_version": catalog.version,
            "model": model,
        }
        trace_path = run_dir / "trace.json"
        trace_path.write_text(json.dumps(full_trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({**full_trace, "trace_file": str(trace_path.resolve())}, ensure_ascii=False, indent=2))
        return int(trace["status"] == "failed")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
