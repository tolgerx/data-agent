"""Versioned runtime isolated from the frozen v1 evaluation agent."""

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from typing import Any

from .agent import (
    DataAgentOrchestrator, _call_sql_generator, _compact_subagent_observation,
    _extract_prior_context, _load_selected_ddl, _normalize_string_list, detect_security_violation,
)
from .catalog import Catalog
from .model import Attempt, Generator, ModelCall, ModelError, OpenAIGenerator
from .repair_guard_v2 import select_effective_attempt
from .semantic_diagnostics_v2 import diagnose_sql_v2
from .semantic_index import SemanticIndex
from .sqlite_query import QueryError, SQLiteQuery


def is_v2_catalog(catalog: Catalog) -> bool:
    return bool(catalog.dimensions or catalog.metric_dimension_compatibility or "-v2" in catalog.version)


def resolve_runtime_version(catalog: Catalog, runtime_version: str = "auto") -> str:
    if runtime_version not in ("auto", "v1", "v2"):
        raise ValueError("runtime_version 须为 auto、v1 或 v2")
    if runtime_version == "auto":
        return "v2" if is_v2_catalog(catalog) else "v1"
    return runtime_version


def run_sql_subagent_v2(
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
    """Generate, statically diagnose (`v2`), execute, and repair a single-step SQL query."""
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
    attempts: list[dict[str, Any]] = []
    for round_index in range(repairs + 1):
        attempt: dict[str, Any] = {
            "round": round_index, "sql": None, "error": None, "diagnostic": None,
        }
        attempts.append(attempt)
        try:
            draft = _call_sql_generator(generator, sub_question, prompt_context, history)
        except ModelError as error:
            attempt.update(action="model_error", execution_status="model_error", error=str(error))
            break
        if draft["action"] == "clarify":
            attempt.update(action="clarify", execution_status="clarification", message=draft["message"])
            break

        sql = draft["sql"]
        attempt.update(action="sql", sql=sql)
        try:
            result = executor.execute(sql)
        except QueryError as error:
            attempt.update(execution_status="execution_error", error=str(error))
        else:
            if result["truncated"]:
                attempt.update(
                    execution_status="truncated",
                    error="查询结果超过 200 行被截断，请检查是否遗漏外层聚合（如 COUNT(*)）或补充合理筛选/LIMIT。",
                )
            else:
                diagnostic = asdict(diagnose_sql_v2(sql, catalog, question=sub_question))
                attempt.update(execution_status="executed", diagnostic=diagnostic, result=result)
                if diagnostic["status"] != "violation":
                    break
                attempt["error"] = "\n".join(
                    f"{finding['message']} [{finding['evidence']}]" for finding in diagnostic["findings"]
                )
        history.append({"sql": sql, "error": attempt["error"]})

    selected, rollback, reason = select_effective_attempt(
        attempts, preserve_clarification=True, prefer_clean_diagnostic=True,
    )
    status = "failed"
    if selected["execution_status"] == "clarification":
        status = "clarification"
    elif rollback or (selected["execution_status"] == "executed" and selected["diagnostic"]["status"] != "violation"):
        status = "success"
    result = selected.get("result") if status == "success" else None
    for attempt in attempts:
        attempt.pop("result", None)
    return {
        "sub_question": sub_question,
        "status": status,
        "sql": selected["sql"],
        "result": result,
        "message": selected.get("message") or selected["error"],
        "diagnostic": selected["diagnostic"],
        "attempts": attempts,
        "retrieval_evidence": retrieval_evidence,
        "rollback_triggered": rollback,
        "rollback_reason": reason,
    }


class DataAgentV2Orchestrator(DataAgentOrchestrator):
    """Mirror the frozen ReAct event loop, dispatching SQL to the v2 subagent."""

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
                "catalog_version": self.catalog.version,
                "diagnostics_version": "v2",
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
                "catalog_version": self.catalog.version,
                "diagnostics_version": "v2",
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
                sub_result = run_sql_subagent_v2(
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
