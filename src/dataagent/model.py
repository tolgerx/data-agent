import json
import math
import re
from collections.abc import Callable, Mapping
from time import monotonic, sleep
from typing import Literal, Protocol, TypedDict

from openai import APIError, OpenAI, RateLimitError, omit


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
PromptContext = Mapping[str, object]
Generator = Callable[[str, PromptContext, Attempt | None], Draft]


class OpenAIGenerator(Protocol):
    def __call__(
        self, question: str, context: PromptContext, previous: Attempt | None, *,
        attempts: list[Attempt] | None = None, instruction: str | None = None,
    ) -> Draft: ...


class ModelCall(TypedDict):
    response_model: str | None
    raw_output: str | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    elapsed_ms: int
    error: str | None


class ModelError(Exception):
    pass


REASONING_EFFORTS = ("minimal", "low", "medium", "high", "xhigh")

SYSTEM_PROMPT = """你是订单数据库的中文查询助手。依据提供的数据库结构和业务信息回答问题。
只使用提供的表和字段。遵循列出的业务口径，尤其是过滤条件、去重粒度和金额单位。
生成单条以 SELECT 或 WITH 开头的只读 SQLite SQL，返回一个 JSON 对象：
{"action":"sql","sql":"SELECT ..."}
如果口径有歧义、数据不足，或无法在允许范围内回答，返回：
{"action":"clarify","message":"用中文说明需要补充的信息或缺少的数据"}
有上一轮错误时，结合原问题修正 SQL，保持原有业务口径。只输出 JSON，无代码围栏。
"""


def _rate_limit_delay(error: RateLimitError, retry_index: int, base_wait: float) -> float:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    raw = headers.get("retry-after") if headers is not None else None
    if raw is not None:
        try:
            parsed = float(raw)
        except (TypeError, ValueError):
            parsed = None
        if parsed is not None and math.isfinite(parsed) and parsed >= 0:
            return parsed
    return base_wait * (retry_index + 1)


def _strip_json_fence(content: str | None) -> dict:
    cleaned = (content or "").strip()
    if fence := re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", cleaned, re.I | re.S):
        cleaned = fence.group(1)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as error:
        raise ModelError("模型返回的内容不是有效 JSON。") from error
    if not isinstance(payload, dict):
        raise ModelError("模型返回的 JSON 顶层必须是对象。")
    return payload


def call_openai_json(
    client: OpenAI,
    model: str,
    *,
    system_prompt: str,
    prompt: Mapping[str, object],
    temperature: float | None = None,
    disable_thinking: bool = False,
    reasoning_effort: str | None = None,
    rate_limit_retries: int = 0,
    rate_limit_wait: float = 20.0,
    json_object: bool = False,
    record_call: Callable[[ModelCall], None] | None = None,
) -> dict:
    """Call an OpenAI-compatible chat completion API and parse a JSON object response."""
    started = monotonic()
    call: ModelCall = {
        "response_model": None,
        "raw_output": None,
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "elapsed_ms": 0,
        "error": None,
    }
    try:
        for retry in range(rate_limit_retries + 1):
            try:
                response = client.chat.completions.create(
                    model=model,
                    temperature=omit if temperature is None else temperature,
                    reasoning_effort=omit if reasoning_effort is None else reasoning_effort,
                    response_format={"type": "json_object"} if json_object else omit,
                    extra_body={"thinking": {"type": "disabled"}} if disable_thinking else None,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                    ],
                )
                break
            except RateLimitError as error:
                if retry >= rate_limit_retries:
                    raise
                wait_seconds = _rate_limit_delay(error, retry, rate_limit_wait)
                if wait_seconds > 0:
                    sleep(wait_seconds)
        call["response_model"] = response.model
        if usage := response.usage:
            call["input_tokens"] = usage.prompt_tokens
            call["output_tokens"] = usage.completion_tokens
            call["total_tokens"] = usage.total_tokens
        content = response.choices[0].message.content if response.choices else None
        call["raw_output"] = content
        return _strip_json_fence(content)
    except APIError as error:
        call["error"] = f"模型请求失败（{type(error).__name__}）。"
        raise ModelError(call["error"]) from error
    except ModelError as error:
        call["error"] = str(error)
        raise
    finally:
        if record_call is not None:
            call["elapsed_ms"] = round((monotonic() - started) * 1000)
            record_call(call)


def validate_openai_options(
    *,
    disable_thinking: bool = False,
    reasoning_effort: str | None = None,
    rate_limit_retries: int = 0,
    rate_limit_wait: float = 20.0,
) -> None:
    if disable_thinking and reasoning_effort is not None:
        raise ValueError("disable_thinking 与 reasoning_effort 不能同时启用。")
    if reasoning_effort is not None and reasoning_effort not in REASONING_EFFORTS:
        raise ValueError(f"reasoning_effort 须为 {', '.join(REASONING_EFFORTS)} 之一。")
    if type(rate_limit_retries) is not int or rate_limit_retries < 0:
        raise ValueError("rate_limit_retries 须为不小于 0 的整数。")
    if not math.isfinite(rate_limit_wait) or rate_limit_wait < 0:
        raise ValueError("rate_limit_wait 须为不小于 0 的有限数值。")


def openai_generator(
    client: OpenAI,
    model: str,
    *,
    temperature: float | None = None,
    disable_thinking: bool = False,
    reasoning_effort: str | None = None,
    rate_limit_retries: int = 0,
    rate_limit_wait: float = 20.0,
    record_call: Callable[[ModelCall], None] | None = None,
) -> OpenAIGenerator:
    validate_openai_options(
        disable_thinking=disable_thinking,
        reasoning_effort=reasoning_effort,
        rate_limit_retries=rate_limit_retries,
        rate_limit_wait=rate_limit_wait,
    )

    def generate(
        question: str, context: PromptContext, previous: Attempt | None, *,
        attempts: list[Attempt] | None = None, instruction: str | None = None,
    ) -> Draft:
        prompt: dict[str, object] = {"question": question, "catalog": context}
        if attempts is None:
            prompt["previous_attempt"] = previous
        else:
            prompt["attempts"] = attempts
        if instruction is not None:
            prompt["instruction"] = instruction
        return parse_draft_payload(
            call_openai_json(
                client,
                model,
                system_prompt=SYSTEM_PROMPT,
                prompt=prompt,
                temperature=temperature,
                disable_thinking=disable_thinking,
                reasoning_effort=reasoning_effort,
                rate_limit_retries=rate_limit_retries,
                rate_limit_wait=rate_limit_wait,
                record_call=record_call,
            )
        )

    return generate


def parse_draft_payload(payload: object) -> Draft:
    if isinstance(payload, dict):
        if payload.get("action") == "sql" and isinstance(payload.get("sql"), str):
            if sql := payload["sql"].strip():
                return {"action": "sql", "sql": sql}
        if payload.get("action") == "clarify" and isinstance(payload.get("message"), str):
            if message := payload["message"].strip():
                return {"action": "clarify", "message": message}
    raise ModelError("模型返回的内容缺少有效 SQL 或澄清说明。")


def parse_draft(content: str | None) -> Draft:
    return parse_draft_payload(_strip_json_fence(content))
