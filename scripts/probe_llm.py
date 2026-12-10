"""Run a minimal 1-call OpenAI-compatible LLM pre-flight probe without logging secrets."""

import argparse
import json
import math
import os
import sys
from pathlib import Path

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dataagent.model import REASONING_EFFORTS, ModelCall, ModelError, openai_generator


DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
PROBE_QUESTION = "已交付订单数是多少？"
PROBE_CONTEXT = {
    "schema": {
        "tables": {
            "orders": {
                "columns": [
                    {"name": "order_id", "type": "TEXT", "constraints": "PRIMARY KEY"},
                    {"name": "order_status", "type": "TEXT"},
                ]
            }
        }
    },
    "business_semantics": {
        "metrics": [
            {
                "name": "已交付订单数",
                "entity_key": ["orders.order_id"],
                "required_filters": ["orders.order_status = 'delivered'"],
                "formula": "COUNT(DISTINCT orders.order_id)",
            }
        ],
        "value_mappings": {"orders.order_status": {"已交付": "delivered"}},
    },
}


def load_env_file(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE lines from an env file without printing or overriding process env."""
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            loaded[key] = value
    return loaded


def resolve_setting(name: str, env_file_values: dict[str, str]) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    file_value = env_file_values.get(name)
    return file_value if file_value else None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=None, help="OpenAI 兼容接口地址，默认读取 GEMINI_BASE_URL")
    parser.add_argument("--api-key-env", default="GEMINI_API_KEY", help="存放 API Key 的环境变量名")
    parser.add_argument("--model", required=True, help="待探活的模型名，例如 gemini-4-hydrogen 或 gemini-4-neon")
    parser.add_argument(
        "--reasoning-effort",
        choices=(*REASONING_EFFORTS, "none", ""),
        default="low",
        help="推理强度；传 none 或空字符串表示不发送该字段",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="采样温度；Gemini 4 默认省略该参数以符合官方规范",
    )
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.temperature is not None and (not math.isfinite(args.temperature) or not 0 <= args.temperature <= 2):
        raise SystemExit("temperature 须为 0 到 2 之间的有限数值。")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise SystemExit("timeout 须为大于 0 的有限数值。")

    env_values = load_env_file(args.env_file)
    base_url = args.base_url or resolve_setting("GEMINI_BASE_URL", env_values) or DEFAULT_GEMINI_BASE_URL
    api_key = resolve_setting(args.api_key_env, env_values)
    reasoning_effort = None if args.reasoning_effort in ("none", "") else args.reasoning_effort

    if not api_key:
        output = {
            "model_requested": args.model,
            "response_model": None,
            "temperature": args.temperature,
            "reasoning_effort": reasoning_effort,
            "draft": None,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "elapsed_ms": 0,
            "error": f"未检测到环境变量或 {args.env_file} 中的 {args.api_key_env}。",
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 1

    calls: list[ModelCall] = []
    draft = None
    error_message: str | None = None
    with OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=args.timeout) as client:
        generate = openai_generator(
            client,
            args.model,
            temperature=args.temperature,
            reasoning_effort=reasoning_effort,
            record_call=calls.append,
        )
        try:
            draft = generate(PROBE_QUESTION, PROBE_CONTEXT, None)
        except ModelError as failure:
            error_message = str(failure)

    call = calls[0] if calls else {}
    output = {
        "model_requested": args.model,
        "response_model": call.get("response_model"),
        "temperature": args.temperature,
        "reasoning_effort": reasoning_effort,
        "draft": draft,
        "input_tokens": call.get("input_tokens"),
        "output_tokens": call.get("output_tokens"),
        "total_tokens": call.get("total_tokens"),
        "elapsed_ms": call.get("elapsed_ms", 0),
        "error": error_message or call.get("error"),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if draft is not None and error_message is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
