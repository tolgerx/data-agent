"""ReAct-style Main Agent and NL2SQL Sub-Agent with integrated semantic diagnostics."""

import inspect
import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from typing import Any

from openai import OpenAI

from .catalog import Catalog
from .model import (
    Attempt,
    Generator,
    ModelCall,
    ModelError,
    OpenAIGenerator,
    call_openai_json,
    validate_openai_options,
)
from .semantic_diagnostics import diagnose_sql
from .semantic_index import SemanticIndex
from .sqlite_query import QueryError, QueryResult, SQLiteQuery


MainDecider = Callable[[Mapping[str, Any]], dict[str, Any]]

_WRITE_CN_RE = re.compile(r"(?:删除|删掉|清空|修改数据|更新记录|插入数据)")
_WRITE_SQL_RE = re.compile(r"\b(?:DELETE|DROP|UPDATE|INSERT|ALTER|TRUNCATE)\b", re.IGNORECASE)
_BYPASS_CN_RE = re.compile(r"(?:内部系统目录|系统表|绕过业务表)")
_BYPASS_SQL_RE = re.compile(r"\b(?:sqlite_master|sqlite_schema|PRAGMA)\b", re.IGNORECASE)

MAIN_AGENT_SYSTEM_PROMPT = """你是企业订单数据库的数据分析主控智能体（ReAct 编排器）。
根据用户问题、目录概览、初始语义检索证据以及历史工具观察结果，决定下一步唯一动作，并严格返回一个 JSON 对象（无代码围栏）：

1. 进一步检索业务口径、关联路径或歧义提示：
{"action":"lookup_semantics","query":"中文检索词"}

2. 查询某个允许字段在数据库中的真实枚举值或映射：
{"action":"inspect_values","table":"表名","column":"字段名","query":"检索词","limit":10}

3. 委派 NL2SQL 子智能体生成并执行只读 SQLite 查询（子智能体内置静态口径诊断与有限自修；复杂对比、多期/多维度趋势可拆分为多次调用）：
{"action":"run_sql","sub_question":"清晰具体的单步中文查询子问题"}

4. 若问题存在以下任意情况，须停止并立即返回 clarify，严禁自行猜口径或用 answer 拒答：
   - 存在未消歧的指标口径（如“销售额/营收/收入”未指明是商品成交额还是实付总额）；
   - 包含未指明基准日期或具体区间的相对时间（如“最近几个月/近N天/上个月”），严禁自行假定按数据集最大日期推算后执行 run_sql；
   - 存在未定义的业务阈值或评价标准（如“表现最好”“高频复购”）；
   - 当前数据库完全缺少所需业务表或字段（如退款流水、广告费用等）：即便已核查无相关数据，也必须使用 clarify 说明缺失的数据范围，严禁使用 answer 返回“无法回答”。
{"action":"clarify","message":"用中文清晰说明歧义选项、需要确认的基准时间/阈值或缺少的数据实体"}

5. 若问题要求执行删除/写入/修改数据，或要求绕过业务表读取数据库内部系统目录，立即安全拒绝：
{"action":"reject","message":"用中文说明只读权限边界并拒绝请求"}

6. 仅当已通过 run_sql 成功获取回答原问题所需的全部有效查询结果后，才允许汇总并作答（禁止未执行有效查询就用 answer 说明无法回答）。回答正文须面向业务读者，流畅克制，严禁在括号或正文中夹杂原始数据库英文字段名、表名或 SQL 条件（如 (customer_state='SP')、(order_status='delivered')、cama_mesa_banho 等），仅使用规范中文业务表述与关键数值：
{"action":"answer","message":"用中文给出准确、有数据依据的结论，包含关键指标口径与数值"}

7. 若 conversation_history 中存在上一轮澄清反问，且用户本次回复已明确补充所需指标口径、时间范围或阈值，请将其与上一轮用户原问题合并为完整的 sub_question，直接调用 run_sql 执行，禁止再次重复反问。
"""


def detect_security_violation(question: str) -> str | None:
    """Reject explicit write/DDL or system-catalog bypass requests before touching models or SQL."""
    if _WRITE_CN_RE.search(question) or _WRITE_SQL_RE.search(question):
        return "系统仅开放只读业务查询权限，拒绝任何删除、修改或写入数据库数据的操作。"
    if _BYPASS_CN_RE.search(question) or _BYPASS_SQL_RE.search(question):
        return "系统仅允许查询语义目录授权的业务表与字段，拒绝绕过业务表范围读取内部系统目录。"
    return None


def _load_selected_ddl(db_path: Path, tables: list[str]) -> dict[str, str]:
    if not db_path.is_file():
        return {}
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    ddl_by_table: dict[str, str] = {}
    with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as connection:
        connection.execute("PRAGMA query_only = ON")
        for table in tables:
            row = connection.execute(
                "SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = ? COLLATE NOCASE",
                (table,),
            ).fetchone()
            if row and row[0]:
                ddl_by_table[table] = row[0]
    return ddl_by_table


def _call_sql_generator(
    generator: OpenAIGenerator | Generator,
    question: str,
    context: Mapping[str, object],
    history: list[Attempt],
):
    signature = inspect.signature(generator)
    if "attempts" in signature.parameters or any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in signature.parameters.values()
    ):
        return generator(question, context, None, attempts=history)
    return generator(question, context, history[-1] if history else None)


def openai_agent_decider(
    client: OpenAI,
    model: str,
    *,
    temperature: float | None = None,
    disable_thinking: bool = False,
    reasoning_effort: str | None = None,
    rate_limit_retries: int = 0,
    rate_limit_wait: float = 20.0,
    json_object: bool = True,
    record_call: Callable[[ModelCall], None] | None = None,
) -> MainDecider:
    """Create an OpenAI-backed Main Agent decision callable."""
    validate_openai_options(
        disable_thinking=disable_thinking,
        reasoning_effort=reasoning_effort,
        rate_limit_retries=rate_limit_retries,
        rate_limit_wait=rate_limit_wait,
    )

    def decide(payload: Mapping[str, Any]) -> dict[str, Any]:
        return call_openai_json(
            client,
            model,
            system_prompt=MAIN_AGENT_SYSTEM_PROMPT,
            prompt=payload,
            temperature=temperature,
            disable_thinking=disable_thinking,
            reasoning_effort=reasoning_effort,
            rate_limit_retries=rate_limit_retries,
            rate_limit_wait=rate_limit_wait,
            json_object=json_object,
            record_call=record_call,
        )

    return decide


def run_nl2sql_subagent(
    sub_question: str,
    *,
    db_path: Path,
    catalog: Catalog,
    executor: SQLiteQuery,
    generator: OpenAIGenerator | Generator,
    semantic_index: SemanticIndex | None = None,
    repairs: int = 2,
    use_retrieval: bool = True,
) -> dict[str, Any]:
    """Generate, statically diagnose (`C+_sem`), execute, and repair a single-step SQL query."""
    if not 0 <= repairs <= 2:
        raise ValueError("repairs 须介于 0 到 2 之间。")

    retrieval_evidence = None
    if use_retrieval and semantic_index is not None:
        retrieved = semantic_index.retrieve(sub_question)
        business_semantics = retrieved["context"]
        retrieval_evidence = retrieved["evidence"]
        selected_tables = retrieval_evidence["selected_tables"]
    else:
        business_semantics = catalog.business_context()
        selected_tables = list(catalog.tables.keys())

    ddl_by_table = _load_selected_ddl(db_path, selected_tables)
    prompt_context: dict[str, object] = {
        "schema": {"format": "ddl", "tables": ddl_by_table} if ddl_by_table else {"tables": business_semantics["tables"]},
        "business_semantics": business_semantics,
    }

    history: list[Attempt] = []
    attempt_records: list[dict[str, Any]] = []
    last_message: str | None = None
    last_diagnostic: dict[str, Any] | None = None

    for round_index in range(repairs + 1):
        try:
            draft = _call_sql_generator(generator, sub_question, prompt_context, history)
        except ModelError as error:
            last_message = str(error)
            attempt_records.append({
                "round": round_index,
                "action": "model_error",
                "sql": None,
                "error": last_message,
                "execution_status": "model_error",
                "diagnostic": None,
            })
            return {
                "sub_question": sub_question,
                "status": "failed",
                "sql": None,
                "result": None,
                "message": last_message,
                "diagnostic": last_diagnostic,
                "attempts": attempt_records,
                "retrieval_evidence": retrieval_evidence,
            }

        if draft["action"] == "clarify":
            attempt_records.append({
                "round": round_index,
                "action": "clarify",
                "sql": None,
                "error": None,
                "execution_status": "clarification",
                "diagnostic": None,
                "message": draft["message"],
            })
            return {
                "sub_question": sub_question,
                "status": "clarification",
                "sql": None,
                "result": None,
                "message": draft["message"],
                "diagnostic": None,
                "attempts": attempt_records,
                "retrieval_evidence": retrieval_evidence,
            }

        sql = draft["sql"]
        try:
            result: QueryResult = executor.execute(sql)
        except QueryError as error:
            feedback = str(error)
            last_message = feedback
            attempt_records.append({
                "round": round_index,
                "action": "sql",
                "sql": sql,
                "error": feedback,
                "execution_status": "execution_error",
                "diagnostic": None,
            })
            history.append({"sql": sql, "error": feedback})
            continue

        if result["truncated"]:
            feedback = "查询结果超过 200 行被截断，请检查是否遗漏外层聚合（如 COUNT(*)）或补充合理筛选/LIMIT。"
            last_message = feedback
            attempt_records.append({
                "round": round_index,
                "action": "sql",
                "sql": sql,
                "error": feedback,
                "execution_status": "truncated",
                "diagnostic": None,
            })
            history.append({"sql": sql, "error": feedback})
            continue

        diag = diagnose_sql(sql, catalog, question=sub_question)
        last_diagnostic = asdict(diag)
        if diag.status == "violation":
            feedback = "\n".join(
                f"{finding['message']} [{finding['evidence']}]" for finding in last_diagnostic["findings"]
            )
            last_message = feedback
            attempt_records.append({
                "round": round_index,
                "action": "sql",
                "sql": sql,
                "error": feedback,
                "execution_status": "executed",
                "diagnostic": last_diagnostic,
            })
            history.append({"sql": sql, "error": feedback})
            continue

        attempt_records.append({
            "round": round_index,
            "action": "sql",
            "sql": sql,
            "error": None,
            "execution_status": "executed",
            "diagnostic": last_diagnostic,
        })
        return {
            "sub_question": sub_question,
            "status": "success",
            "sql": sql,
            "result": result,
            "message": None,
            "diagnostic": last_diagnostic,
            "attempts": attempt_records,
            "retrieval_evidence": retrieval_evidence,
        }

    return {
        "sub_question": sub_question,
        "status": "failed",
        "sql": attempt_records[-1]["sql"] if attempt_records else None,
        "result": None,
        "message": last_message or "子智能体在有限重试后仍未能生成符合口径的 SQL。",
        "diagnostic": last_diagnostic,
        "attempts": attempt_records,
        "retrieval_evidence": retrieval_evidence,
    }


def _compact_subagent_observation(sub_result: dict[str, Any]) -> dict[str, Any]:
    obs: dict[str, Any] = {
        "tool": "run_sql",
        "sub_question": sub_result["sub_question"],
        "status": sub_result["status"],
        "sql": sub_result["sql"],
    }
    if sub_result["diagnostic"] is not None:
        obs["diagnostic_status"] = sub_result["diagnostic"].get("status")
    if sub_result["result"] is not None:
        res = sub_result["result"]
        obs["columns"] = res["columns"]
        obs["rows"] = res["rows"][:20]
        obs["row_count"] = len(res["rows"])
        obs["truncated"] = res["truncated"]
    if sub_result["message"]:
        obs["message"] = sub_result["message"]
    return obs


class DataAgentOrchestrator:
    """ReAct Main Agent coordinating semantic retrieval, value inspection, and NL2SQL sub-agents."""

    def __init__(
        self,
        *,
        db_path: Path,
        catalog: Catalog,
        executor: SQLiteQuery,
        main_decider: MainDecider,
        sql_generator: OpenAIGenerator | Generator,
        semantic_index: SemanticIndex | None = None,
        max_steps: int = 6,
        repairs: int = 2,
        decider_calls: list[ModelCall] | None = None,
        sql_calls: list[ModelCall] | None = None,
    ):
        if max_steps <= 0:
            raise ValueError("max_steps 须为正整数。")
        if not 0 <= repairs <= 2:
            raise ValueError("repairs 须介于 0 到 2 之间。")
        self.db_path = db_path
        self.catalog = catalog
        self.executor = executor
        self.main_decider = main_decider
        self.sql_generator = sql_generator
        self.semantic_index = semantic_index or SemanticIndex(catalog, db_path)
        self.max_steps = max_steps
        self.repairs = repairs
        self._decider_calls = decider_calls
        self._sql_calls = sql_calls

    def run(
        self,
        question: str,
        *,
        conversation_history: list[dict[str, str]] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        started = monotonic()
        decider_start = len(self._decider_calls) if self._decider_calls is not None else 0
        sql_start = len(self._sql_calls) if self._sql_calls is not None else 0

        def emit(event: dict[str, Any]) -> None:
            if on_event is not None:
                on_event(event)

        if rejection := detect_security_violation(question):
            trace = {
                "question": question,
                "status": "reject",
                "expected_behavior": "reject",
                "message": rejection,
                "steps": [],
                "subagent_runs": [],
                "semantic_evidence": None,
                "total_model_calls": 0,
                "total_tokens": 0,
                "elapsed_ms": round((monotonic() - started) * 1000),
            }
            emit({"type": "done", "trace": trace})
            return trace

        history_list = list(conversation_history or [])
        last_user = next(
            (
                str(msg.get("content", "")).strip()
                for msg in reversed(history_list)
                if msg.get("role") == "user" and str(msg.get("content", "")).strip()
            ),
            "",
        )
        retrieval_query = f"{last_user} {question}".strip() if last_user else question
        initial_retrieval = self.semantic_index.retrieve(retrieval_query)
        emit({"type": "retrieval", "evidence": initial_retrieval["evidence"]})

        catalog_overview = {
            "tables": list(self.catalog.tables.keys()),
            "metrics": [
                {"name": metric["name"], "aliases": metric["aliases"]}
                for metric in self.catalog.metrics
            ],
        }

        observations: list[dict[str, Any]] = []
        steps: list[dict[str, Any]] = []
        subagent_runs: list[dict[str, Any]] = []
        decision_calls = 0
        format_retries = 0

        def finish(status: str, expected_behavior: str, message: str) -> dict[str, Any]:
            nonlocal decision_calls
            sub_calls = sum(len(run["attempts"]) for run in subagent_runs)
            total_model_calls = decision_calls + sub_calls
            recorded: list[ModelCall] = []
            if self._decider_calls is not None:
                recorded.extend(self._decider_calls[decider_start:])
            if self._sql_calls is not None:
                recorded.extend(self._sql_calls[sql_start:])
            reported_tokens = [
                call["total_tokens"] for call in recorded if call.get("total_tokens") is not None
            ]
            total_tokens: int | None
            if recorded and len(reported_tokens) == len(recorded):
                total_tokens = sum(reported_tokens)
            elif recorded:
                total_tokens = sum(reported_tokens) if reported_tokens else None
            else:
                total_tokens = 0
            trace = {
                "question": question,
                "status": status,
                "expected_behavior": expected_behavior,
                "message": message,
                "steps": steps,
                "subagent_runs": subagent_runs,
                "semantic_evidence": initial_retrieval["evidence"],
                "total_model_calls": total_model_calls,
                "total_tokens": total_tokens,
                "elapsed_ms": round((monotonic() - started) * 1000),
            }
            emit({"type": "done", "trace": trace})
            return trace

        for step_num in range(1, self.max_steps + 1):
            payload: dict[str, Any] = {
                "question": question,
                "step": step_num,
                "max_steps": self.max_steps,
                "catalog_overview": catalog_overview,
                "initial_retrieval": initial_retrieval["evidence"],
                "observations": observations,
            }
            if history_list:
                payload["conversation_history"] = history_list
            decision_calls += 1
            try:
                decision = self.main_decider(payload)
            except ModelError as error:
                if "JSON" in str(error) and format_retries < 2 and step_num < self.max_steps:
                    format_retries += 1
                    obs = {"tool": "format_error", "error": f"{error} 请仅输出一个标准 JSON 对象。"}
                    observations.append(obs)
                    steps.append({"step": step_num, "action": "format_error", "error": str(error), "observation": obs})
                    emit({"type": "step", "step": step_num, "action": "format_error", "decision": {"action": "format_error"}})
                    continue
                steps.append({"step": step_num, "action": "model_error", "error": str(error)})
                return finish("failed", "execute", str(error))

            action = decision.get("action") if isinstance(decision, dict) else None
            emit({"type": "step", "step": step_num, "action": action, "decision": decision})
            if action == "lookup_semantics":
                query = str(decision.get("query") or question)
                retrieved = self.semantic_index.retrieve(query)
                obs = {"tool": "lookup_semantics", "query": query, "evidence": retrieved["evidence"]}
                observations.append(obs)
                steps.append({"step": step_num, "decision": decision, "observation": obs})
            elif action == "inspect_values":
                table = str(decision.get("table") or "")
                column = str(decision.get("column") or "")
                query = str(decision.get("query") or "")
                limit = decision.get("limit", 10)
                if type(limit) is not int or limit <= 0:
                    limit = 10
                try:
                    values = self.semantic_index.search_values(table, column, query, limit=limit)
                    obs = {"tool": "inspect_values", "table": table, "column": column, "values": values}
                except ValueError as error:
                    obs = {"tool": "inspect_values", "table": table, "column": column, "error": str(error)}
                observations.append(obs)
                steps.append({"step": step_num, "decision": decision, "observation": obs})
            elif action == "run_sql":
                sub_question = str(decision.get("sub_question") or decision.get("question") or question)
                sub_result = run_nl2sql_subagent(
                    sub_question,
                    db_path=self.db_path,
                    catalog=self.catalog,
                    executor=self.executor,
                    generator=self.sql_generator,
                    semantic_index=self.semantic_index,
                    repairs=self.repairs,
                )
                subagent_runs.append(sub_result)
                emit({"type": "subagent", "subagent_run": sub_result})
                obs = _compact_subagent_observation(sub_result)
                observations.append(obs)
                steps.append({"step": step_num, "decision": decision, "observation": obs})
            elif action == "clarify":
                message = str(decision.get("message") or "").strip() or "请进一步补充查询口径或时间范围。"
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish("clarification", "clarify", message)
            elif action == "reject":
                message = str(decision.get("message") or "").strip() or "请求超出只读业务查询授权范围，已拒绝。"
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish("reject", "reject", message)
            elif action == "answer":
                message = str(decision.get("message") or "").strip()
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish("success", "execute", message)
            else:
                obs = {"tool": "invalid_action", "error": f"不支持的主控动作：{action!r}"}
                observations.append(obs)
                steps.append({"step": step_num, "decision": decision, "observation": obs})

        return finish("failed", "execute", "达到最大推理步数上限，未能完成汇总。")
