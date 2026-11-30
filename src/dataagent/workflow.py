from typing import Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph

from .catalog import Catalog, CatalogContext
from .model import Attempt, Generator, ModelError
from .sqlite_query import QueryError, QueryResult, SQLiteQuery


class QueryState(TypedDict):
    question: str
    attempts: NotRequired[list[Attempt]]
    context: NotRequired[CatalogContext]
    sql: NotRequired[str]
    status: NotRequired[Literal["pending", "success", "failed", "clarification"]]
    result: NotRequired[QueryResult]
    message: NotRequired[str | None]


def build_query_graph(catalog: Catalog, executor: SQLiteQuery, generate: Generator, repairs: int = 2):
    if not 0 <= repairs <= 2:
        raise ValueError("修正次数须介于 0 和 2 之间。")

    def retrieve(state: QueryState):
        return {"context": catalog.context_for(state["question"]), "attempts": []}

    def draft_sql(state: QueryState):
        attempts = state["attempts"]
        try:
            draft = generate(
                state["question"], state["context"], attempts[-1] if attempts else None
            )
        except ModelError as error:
            return {
                "status": "failed",
                "message": str(error),
                "attempts": [*attempts, {"sql": None, "error": str(error)}],
            }
        if draft["action"] == "clarify":
            return {
                "status": "clarification",
                "message": draft["message"],
                "attempts": [*attempts, {"sql": None, "error": None}],
            }
        return {"status": "pending", "message": None, "sql": draft["sql"]}

    def run_sql(state: QueryState):
        sql = state["sql"]
        attempts = state["attempts"]
        try:
            result = executor.execute(sql)
        except QueryError as error:
            return {
                "status": "failed",
                "message": str(error),
                "attempts": [*attempts, {"sql": sql, "error": str(error)}],
            }
        return {
            "status": "success",
            "result": result,
            "attempts": [*attempts, {"sql": sql, "error": None}],
        }

    def after_draft(state: QueryState) -> Literal["execute", "__end__"]:
        return "execute" if state["status"] == "pending" else END

    def after_execution(state: QueryState) -> Literal["generate", "__end__"]:
        if state["status"] == "failed" and len(state["attempts"]) <= repairs:
            return "generate"
        return END

    return (
        StateGraph(QueryState)
        .add_node("retrieve", retrieve)
        .add_node("generate", draft_sql)
        .add_node("execute", run_sql)
        .add_edge(START, "retrieve")
        .add_edge("retrieve", "generate")
        .add_conditional_edges("generate", after_draft)
        .add_conditional_edges("execute", after_execution)
        .compile()
    )
