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

4. 若问题存在以下任意情况，须停止并立即返回 clarify，严禁自行猜口径、擅自执行 run_sql 或误用 chat：
   - 存在未消歧的指标口径（如“销售额/营收/收入”未指明是商品成交额还是实付总额）；
   - 包含未指明基准日期或具体区间的相对时间（如“最近几个月/近N天/上个月”）：若请求上下文中未提供 current_date，严禁自行假定按数据集最大日期推算后执行 run_sql，必须返回 clarify；若请求上下文中已提供 current_date（用户当前系统本地日期），请以 current_date 为基准将“今天/昨天/一天前/两天前/近N天/本月”换算为明确的具体日期区间（YYYY-MM-DD）写入 sub_question 后调用 run_sql（若该日期在库内无订单记录，再温和提示暂无数据并建议改查历史区间）；
   - 存在未定义的业务阈值或评价标准（如“表现最好”“高频复购”）；
   - 当前数据库完全缺少所需业务表或字段（如退款流水、广告费用、成本利润等）：即便已核查无相关数据，也必须使用 clarify 用温和业务语言说明缺失范围并给出可切换的目录内替代建议，严禁吐出报错代码或用 answer 返回“无法回答”。
{"action":"clarify","message":"用中文温和清晰说明歧义选项、需确认条件或缺失的数据范围","options":["可点击的选项1","可点击的选项2"]}
其中 options 为 2–3 个简短具体的中文快捷回复胶囊（例如歧义澄清选项或真实存在的替代分析维度）。

5. 若问题要求执行删除/写入/修改数据，或要求绕过业务表读取数据库内部系统目录，立即安全拒绝：
{"action":"reject","message":"用中文说明只读权限边界并拒绝请求"}

6. 仅当已通过 run_sql 成功获取回答原问题所需的全部有效查询结果后，才允许汇总并作答（禁止未执行有效查询就用 answer 说明无法回答）：
   - 像资深商业分析师一样说话：结论先行、关键数值加粗（**...**）、克制客观，严禁“好的！没问题！很高兴为您查询！”等客套话；
   - 严禁在正文或括号中暴露数据库表名、英文字段名或 SQL 条件（如 (customer_state='SP')、(order_status='delivered')、cama_mesa_banho 等）；
   - 严禁编造未通过本次查询获得的数字或占比；若查询返回 0 条或空值，温和说明该筛选条件下暂无数据，并在 follow_ups 中建议放宽或切换条件。
{"action":"answer","message":"用中文给出准确、简洁、有数据依据的商业结论","follow_ups":["紧扣当前维度的下一步追问1","下一步追问2"]}
其中 follow_ups 为 2–3 个基于当前真实目录指标与维度的后续分析建议（严禁虚构不存在的指标如退货率/利润等）。

7. 仅当用户发起寒暄问候、系统能力/连接数据集概览咨询，或询问现有指标的定义与计算公式（如“你能分析什么数据？”“客单价怎么算？”）且无需查询业务明细数据时，直接返回 chat，跳过 SQL 执行（若属于第 4 条的缺失数据/歧义/相对时间问题，严禁使用 chat）：
{"action":"chat","message":"用流畅自然的中文直接解答，不暴露底层英文表名、字段名或 SQL","follow_ups":["推荐切入问题1","推荐切入问题2"]}

8. 多轮对话与上下文继承：若 conversation_history 中存在上一轮澄清反问或已执行过的查询背景（prior_query_context），且用户本轮补充了口径，或发起指代/下钻追问（如“那里约热内卢呢？”“按月拆开看趋势”），须自动继承上一轮未改动的时间、品类、指标与状态约束，仅替换新指定的维度或粒度，合并为完整独立的 sub_question 调用 run_sql 执行，禁止重复反问。
"""


def _normalize_string_list(raw: Any, *, limit: int = 3) -> list[str]:
    if not isinstance(raw, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        text = re.sub(r"\s+", " ", item).strip()
        if not text or len(text) > 60 or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
        if len(cleaned) >= limit:
            break
    return cleaned


def _extract_prior_context(
    history_list: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[str]]:
    for msg in reversed(history_list):
        if msg.get("role") != "assistant":
            continue
        ctx = msg.get("query_context")
        if not isinstance(ctx, dict):
            continue
        sub_questions = _normalize_string_list(ctx.get("sub_questions"), limit=2)
        metrics = _normalize_string_list(ctx.get("metrics"), limit=3)
        values = _normalize_string_list(ctx.get("values"), limit=4)
        if not (sub_questions or metrics or values):
            continue
        prior: dict[str, Any] = {}
        if sub_questions:
            prior["sub_questions"] = sub_questions
        if metrics:
            prior["metrics"] = metrics
        if values:
            prior["values"] = values

        labels: list[str] = []
        seen: set[str] = set()
        for entry in [*metrics, *values]:
            if entry not in seen:
                seen.add(entry)
                labels.append(entry)
            if len(labels) >= 5:
                break
        if not labels and sub_questions:
            q = sub_questions[-1]
            labels.append(q if len(q) <= 24 else f"{q[:24]}…")
        return prior, labels
    return None, []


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
    current_date: str | None = None,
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
    if current_date:
        prompt_context["current_date"] = current_date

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
        conversation_history: list[dict[str, Any]] | None = None,
        current_date: str | None = None,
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
                "options": [],
                "follow_ups": [],
                "inherited_context": [],
                "total_model_calls": 0,
                "total_tokens": 0,
                "elapsed_ms": round((monotonic() - started) * 1000),
            }
            emit({"type": "done", "trace": trace})
            return trace

        history_list = list(conversation_history or [])
        prior_query_context, inherited_labels = _extract_prior_context(history_list)
        last_user = next(
            (
                str(msg.get("content", "")).strip()
                for msg in reversed(history_list)
                if msg.get("role") == "user" and str(msg.get("content", "")).strip()
            ),
            "",
        )
        retrieval_parts: list[str] = []
        if prior_query_context:
            retrieval_parts.extend(prior_query_context.get("sub_questions", []))
            retrieval_parts.extend(prior_query_context.get("values", []))
        if last_user and last_user not in retrieval_parts:
            retrieval_parts.append(last_user)
        retrieval_parts.append(question)
        retrieval_query = " ".join(part for part in retrieval_parts if part).strip()

        initial_retrieval = self.semantic_index.retrieve(retrieval_query)
        retrieval_event: dict[str, Any] = {
            "type": "retrieval",
            "evidence": initial_retrieval["evidence"],
        }
        if inherited_labels:
            retrieval_event["inherited_context"] = inherited_labels
        emit(retrieval_event)

        catalog_overview = {
            "tables": [
                {"name": name, "description": table["description"]}
                for name, table in self.catalog.tables.items()
            ],
            "metrics": [
                {
                    "name": metric["name"],
                    "aliases": metric["aliases"],
                    "definition": metric["definition"],
                    "required_filters": metric.get("required_filters", []),
                }
                for metric in self.catalog.metrics
            ],
        }

        observations: list[dict[str, Any]] = []
        steps: list[dict[str, Any]] = []
        subagent_runs: list[dict[str, Any]] = []
        decision_calls = 0
        format_retries = 0

        def finish(
            status: str,
            expected_behavior: str,
            message: str,
            *,
            options: list[str] | None = None,
            follow_ups: list[str] | None = None,
        ) -> dict[str, Any]:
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
                "options": options or [],
                "follow_ups": follow_ups or [],
                "inherited_context": inherited_labels,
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
            if prior_query_context:
                payload["prior_query_context"] = prior_query_context
            if current_date:
                payload["current_date"] = current_date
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
                return finish("failed", "execute", "当前查询暂时未能完成，请换一种问法或稍后重试。")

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
                    current_date=current_date,
                )
                subagent_runs.append(sub_result)
                emit({"type": "subagent", "subagent_run": sub_result})
                obs = _compact_subagent_observation(sub_result)
                observations.append(obs)
                steps.append({"step": step_num, "decision": decision, "observation": obs})
            elif action == "clarify":
                message = str(decision.get("message") or "").strip() or "请进一步补充查询口径或时间范围。"
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish(
                    "clarification",
                    "clarify",
                    message,
                    options=_normalize_string_list(decision.get("options")),
                )
            elif action == "reject":
                message = str(decision.get("message") or "").strip() or "请求超出只读业务查询授权范围，已拒绝。"
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish("reject", "reject", message)
            elif action == "chat":
                message = str(decision.get("message") or "").strip() or "我可以基于已连接的订单业务数据集为你分析销售与订单表现。"
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish(
                    "chat",
                    "chat",
                    message,
                    follow_ups=_normalize_string_list(decision.get("follow_ups")),
                )
            elif action == "answer":
                message = str(decision.get("message") or "").strip()
                steps.append({"step": step_num, "decision": decision, "observation": None})
                return finish(
                    "success",
                    "execute",
                    message,
                    follow_ups=_normalize_string_list(decision.get("follow_ups")),
                )
            else:
                obs = {"tool": "invalid_action", "error": f"不支持的主控动作：{action!r}"}
                observations.append(obs)
                steps.append({"step": step_num, "decision": decision, "observation": obs})

        return finish("failed", "execute", "当前问题步数较多，暂时未能完成汇总，建议拆分成更具体的条件重试。")
