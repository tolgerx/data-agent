import json
from collections.abc import Callable
from typing import Literal, TypedDict

from openai import APIError, OpenAI

from .catalog import CatalogContext


class Attempt(TypedDict):
    sql: str | None
    error: str | None


class SQLDraft(TypedDict):
    action: Literal["sql"]
    sql: str


class ClarificationDraft(TypedDict):
    action: Literal["clarify"]
    message: str


Draft = SQLDraft | ClarificationDraft
Generator = Callable[[str, CatalogContext, Attempt | None], Draft]


class ModelError(Exception):
    pass


SYSTEM_PROMPT = """你是订单数据库的中文查询助手。依据语义目录的表、字段、关联和指标公式回答问题。
只使用语义目录中的表和字段。遵循列出的业务口径，尤其是过滤条件、去重粒度和金额单位。
生成单条以 SELECT 或 WITH 开头的只读 SQLite SQL，返回一个 JSON 对象：
{"action":"sql","sql":"SELECT ..."}
如果口径有歧义、数据不足，或无法在允许范围内回答，返回：
{"action":"clarify","message":"用中文说明需要补充的信息或缺少的数据"}
有上一轮错误时，结合原问题修正 SQL，保持原有业务口径。只输出 JSON，无代码围栏。
"""


def openai_generator(client: OpenAI, model: str) -> Generator:
    def generate(question: str, context: CatalogContext, previous: Attempt | None) -> Draft:
        prompt = {"question": question, "catalog": context, "previous_attempt": previous}
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                ],
            )
        except APIError as error:
            raise ModelError(f"模型请求失败（{type(error).__name__}）。") from error

        content = response.choices[0].message.content if response.choices else None
        return parse_draft(content)

    return generate


def parse_draft(content: str | None) -> Draft:
    try:
        payload = json.loads(content or "")
    except json.JSONDecodeError as error:
        raise ModelError("模型返回的内容不是有效 JSON。") from error
    if isinstance(payload, dict):
        if payload.get("action") == "sql" and isinstance(payload.get("sql"), str):
            if sql := payload["sql"].strip():
                return {"action": "sql", "sql": sql}
        if payload.get("action") == "clarify" and isinstance(payload.get("message"), str):
            if message := payload["message"].strip():
                return {"action": "clarify", "message": message}
    raise ModelError("模型返回的内容缺少有效 SQL 或澄清说明。")
