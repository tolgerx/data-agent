"""FastAPI SSE server for the lightweight interactive DataAgent web demo."""

import asyncio
from datetime import datetime, timezone
import hmac
import json
import os
import re
import threading
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import OpenAI
from pydantic import BaseModel, Field

from .agent import DataAgentOrchestrator, openai_agent_decider
from .catalog import Catalog
from .eval_inputs import read_jsonl
from .model import ModelCall, openai_generator
from .semantic_index import SemanticIndex
from .sqlite_query import SQLiteQuery


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_MODEL_SPECS = (
    {
        "id": "deepseek-flash",
        "label": "DeepSeek V4.1-Flash",
        "tier": "强档",
        "base_url_env": "LLM_BASE_URL",
        "api_key_env": "LLM_API_KEY",
        "default_base_url": "https://api.deepseek.com",
        "temperature": 0.0,
        "disable_thinking": True,
        "reasoning_effort": None,
        "rate_limit_retries": 0,
        "rate_limit_wait": 10.0,
    },
    {
        "id": "deepseek-v4-pro",
        "label": "DeepSeek V4-Pro",
        "tier": "中档",
        "base_url_env": "LLM_BASE_URL",
        "api_key_env": "LLM_API_KEY",
        "default_base_url": "https://api.deepseek.com",
        "temperature": 0.0,
        "disable_thinking": True,
        "reasoning_effort": None,
        "rate_limit_retries": 0,
        "rate_limit_wait": 10.0,
    },
    {
        "id": "gemini-3.5-flash-lite",
        "label": "Gemini 3.5 Flash-Lite",
        "tier": "弱档",
        "base_url_env": "GEMINI_BASE_URL",
        "api_key_env": "GEMINI_API_KEY",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "temperature": None,
        "disable_thinking": False,
        "reasoning_effort": "low",
        "rate_limit_retries": 3,
        "rate_limit_wait": 15.0,
    },
)


class ChatStreamRequest(BaseModel):
    message: str
    model: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)


class SessionUpsertRequest(BaseModel):
    title: str
    model: str | None = None
    turns: list[dict[str, Any]] = Field(default_factory=list)
    is_replay: bool = False


class SessionRenameRequest(BaseModel):
    title: str


class SessionTitleRequest(BaseModel):
    question: str = ""
    answer: str = ""
    model: str | None = None


def _clean_generated_title(raw: str, fallback: str) -> str:
    def _normalize(text: str) -> str:
        first_line = ""
        for line in text.splitlines():
            stripped = line.strip()
            if stripped:
                first_line = stripped
                break
        cleaned = re.sub(r"^(?:标题|title)\s*[：:]\s*", "", first_line, flags=re.IGNORECASE)
        cleaned = cleaned.strip().strip("\"'“”‘’《》【】「」*#`")
        cleaned = cleaned.rstrip("。？！?!.,，；;：:").strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        return cleaned[:24].strip()

    candidate = _normalize(raw)
    if candidate:
        return candidate
    fb = _normalize(fallback)
    return fb or "新建会话"


def _generate_title_via_llm(
    spec: dict[str, Any],
    api_key: str,
    base_url: str,
    question: str,
    answer: str,
    *,
    timeout: float = 15.0,
) -> str:
    snippet = f"用户问题：{question.strip()}"
    if answer.strip():
        snippet += f"\n回答摘要：{answer.strip()[:240]}"

    kwargs: dict[str, Any] = {
        "model": spec["id"],
        "messages": [
            {
                "role": "system",
                "content": "请根据对话核心主题，生成一个简短凝练的中文会话标题（4~14个字，不加引号、标点或前缀）。只输出标题文本。",
            },
            {"role": "user", "content": snippet},
        ],
        "max_tokens": 40,
    }
    if spec.get("temperature") is not None:
        kwargs["temperature"] = spec["temperature"]
    if spec.get("disable_thinking"):
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    if spec.get("reasoning_effort"):
        kwargs["reasoning_effort"] = spec["reasoning_effort"]

    with OpenAI(base_url=base_url, api_key=api_key, max_retries=0, timeout=timeout) as client:
        resp = client.chat.completions.create(**kwargs)
    content = resp.choices[0].message.content if resp.choices else ""
    return content or ""


def _session_summary(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": data.get("id", ""),
        "title": data.get("title", "新对话"),
        "created_at": data.get("created_at", ""),
        "updated_at": data.get("updated_at", ""),
        "model": data.get("model"),
        "turn_count": len(data.get("turns", [])),
        "is_replay": bool(data.get("is_replay", False)),
        "title_source": data.get("title_source", "auto"),
    }


def _load_env_file(path: Path) -> dict[str, str]:
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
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


def _resolve_setting(name: str, env_values: dict[str, str], fallback: str | None = None) -> str | None:
    return os.environ.get(name) or env_values.get(name) or fallback


def create_app(
    db_path: Path,
    catalog_path: Path,
    *,
    env_file: Path = Path(".env"),
    cases_path: Path = Path("experiments/agent_cases_v1.jsonl"),
    replay_dir: Path = Path("workspace/eval/agent_cases_v1_deepseek_flash"),
    static_dir: Path = Path("web/dist"),
    runs_dir: Path = Path("workspace/runs"),
    sessions_dir: Path = Path("workspace/sessions"),
    query_timeout: float = 10.0,
    request_timeout: float = 60.0,
    orchestrator_factory=None,
    title_generator=None,
) -> FastAPI:
    catalog = Catalog.load(catalog_path)
    semantic_index = SemanticIndex(catalog, db_path)
    executor = SQLiteQuery(db_path, catalog, timeout_seconds=query_timeout)
    spec_by_id = {spec["id"]: spec for spec in _MODEL_SPECS}
    rate_lock = threading.Lock()
    rate_buckets: dict[str, list[float]] = {}

    def _expected_access_code() -> str | None:
        env_values = _load_env_file(env_file)
        raw = _resolve_setting("DEMO_ACCESS_CODE", env_values)
        if raw is None:
            return None
        cleaned = raw.strip()
        return cleaned or None

    def _require_access(request: Request) -> None:
        expected = _expected_access_code()
        if expected is None:
            return
        provided = request.headers.get("X-Access-Code", "")
        if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=401, detail="请输入正确的访问口令。")

    def _rate_limit_rpm() -> int:
        env_values = _load_env_file(env_file)
        raw = _resolve_setting("RATE_LIMIT_RPM", env_values, "20")
        try:
            value = int(str(raw).strip())
        except ValueError:
            return 20
        return max(value, 0)

    def _enforce_rate_limit(request: Request) -> None:
        limit = _rate_limit_rpm()
        if limit <= 0:
            return
        forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        client_ip = forwarded or (request.client.host if request.client else "unknown")
        now = monotonic()
        cutoff = now - 60.0
        with rate_lock:
            recent = [ts for ts in rate_buckets.get(client_ip, []) if ts > cutoff]
            if len(recent) >= limit:
                rate_buckets[client_ip] = recent
                raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试。")
            recent.append(now)
            rate_buckets[client_ip] = recent

    def _resolve_sessions_dir(request: Request) -> Path:
        cid = request.headers.get("X-Client-Id", "").strip()
        if not cid:
            return sessions_dir
        if len(cid) > 64 or not _SAFE_ID_RE.fullmatch(cid):
            raise HTTPException(status_code=400, detail="无效的访客标识。")
        return sessions_dir / cid

    def list_models() -> list[dict[str, Any]]:
        env_values = _load_env_file(env_file)
        items = []
        for spec in _MODEL_SPECS:
            api_key = _resolve_setting(spec["api_key_env"], env_values)
            base_url = _resolve_setting(spec["base_url_env"], env_values, spec["default_base_url"])
            available = bool(api_key and base_url) or orchestrator_factory is not None
            items.append({
                "id": spec["id"],
                "label": spec["label"],
                "tier": spec["tier"],
                "available": available,
            })
        return items

    app = FastAPI(title="DataAgent API", version="1.0.0")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        models = list_models()
        available_ids = [item["id"] for item in models if item["available"]]
        replay_count = 0
        if cases_path.is_file():
            for row in read_jsonl(cases_path):
                cid = row.get("id", "")
                if _SAFE_ID_RE.fullmatch(cid) and (replay_dir / f"{cid}.trace.json").is_file():
                    replay_count += 1
        return {
            "status": "ok",
            "catalog_version": catalog.version,
            "database": db_path.name,
            "models": models,
            "default_model": available_ids[0] if available_ids else _MODEL_SPECS[0]["id"],
            "replay_count": replay_count,
            "auth_required": bool(_expected_access_code()),
        }

    @app.get("/api/auth/verify")
    def verify_auth(request: Request) -> dict[str, Any]:
        _require_access(request)
        return {"ok": True}

    @app.get("/api/catalog")
    def get_catalog(request: Request) -> dict[str, Any]:
        _require_access(request)
        return {
            "version": catalog.version,
            "tables": [
                {
                    "name": name,
                    "description": table["description"],
                    "columns": list(table["columns"].keys()),
                }
                for name, table in catalog.tables.items()
            ],
            "metrics": [
                {
                    "name": metric["name"],
                    "aliases": metric["aliases"],
                    "formula": metric.get("formula"),
                }
                for metric in catalog.metrics
            ],
        }

    @app.get("/api/replay/cases")
    def replay_cases(request: Request) -> dict[str, Any]:
        _require_access(request)
        if not cases_path.is_file():
            return {"cases": []}
        items = []
        for row in read_jsonl(cases_path):
            cid = row.get("id", "")
            has_trace = bool(_SAFE_ID_RE.fullmatch(cid)) and (replay_dir / f"{cid}.trace.json").is_file()
            items.append({
                "id": cid,
                "type": row.get("type"),
                "expected_behavior": row.get("expected_behavior"),
                "question": row.get("question"),
                "has_trace": has_trace,
            })
        return {"cases": items}

    @app.get("/api/replay/cases/{case_id}")
    def replay_case_detail(case_id: str, request: Request) -> dict[str, Any]:
        _require_access(request)
        if not _SAFE_ID_RE.fullmatch(case_id):
            raise HTTPException(status_code=400, detail="无效的案例 ID。")
        trace_path = replay_dir / f"{case_id}.trace.json"
        if not trace_path.is_file():
            raise HTTPException(status_code=404, detail="未找到对应的离线回放轨迹。")
        return json.loads(trace_path.read_text(encoding="utf-8"))

    @app.get("/api/sessions")
    def list_sessions(request: Request) -> dict[str, Any]:
        _require_access(request)
        target_dir = _resolve_sessions_dir(request)
        if not target_dir.is_dir():
            return {"sessions": []}
        summaries: list[dict[str, Any]] = []
        for path in target_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                summaries.append(_session_summary(data))
        summaries.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
        return {"sessions": summaries}

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str, request: Request) -> dict[str, Any]:
        _require_access(request)
        if not _SAFE_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail="无效的会话 ID。")
        target_dir = _resolve_sessions_dir(request)
        session_path = target_dir / f"{session_id}.json"
        if not session_path.is_file():
            raise HTTPException(status_code=404, detail="未找到对应的会话记录。")
        return json.loads(session_path.read_text(encoding="utf-8"))

    @app.put("/api/sessions/{session_id}")
    def upsert_session(session_id: str, body: SessionUpsertRequest, request: Request) -> dict[str, Any]:
        _require_access(request)
        if not _SAFE_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail="无效的会话 ID。")
        target_dir = _resolve_sessions_dir(request)
        target_dir.mkdir(parents=True, exist_ok=True)
        session_path = target_dir / f"{session_id}.json"
        now = datetime.now(timezone.utc).isoformat()
        created_at = now
        existing_title = None
        existing_source = None
        if session_path.is_file():
            try:
                existing = json.loads(session_path.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    if existing.get("created_at"):
                        created_at = str(existing["created_at"])
                    if existing.get("title_source") in ("ai", "user") and str(existing.get("title", "")).strip():
                        existing_title = str(existing["title"]).strip()
                        existing_source = str(existing["title_source"])
            except (OSError, json.JSONDecodeError):
                pass
        title = existing_title or (body.title.strip()[:80] or "新对话")
        title_source = existing_source or "auto"
        record = {
            "id": session_id,
            "title": title,
            "title_source": title_source,
            "created_at": created_at,
            "updated_at": now,
            "model": body.model,
            "turns": body.turns,
            "is_replay": body.is_replay,
        }
        session_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    @app.patch("/api/sessions/{session_id}")
    def rename_session(session_id: str, body: SessionRenameRequest, request: Request) -> dict[str, Any]:
        _require_access(request)
        if not _SAFE_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail="无效的会话 ID。")
        target_dir = _resolve_sessions_dir(request)
        session_path = target_dir / f"{session_id}.json"
        if not session_path.is_file():
            raise HTTPException(status_code=404, detail="未找到对应的会话记录。")
        title = body.title.strip()[:80]
        if not title:
            raise HTTPException(status_code=400, detail="会话标题不能为空。")
        data = json.loads(session_path.read_text(encoding="utf-8"))
        data["title"] = title
        data["title_source"] = "user"
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        session_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return _session_summary(data)

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str, request: Request) -> dict[str, Any]:
        _require_access(request)
        if not _SAFE_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail="无效的会话 ID。")
        target_dir = _resolve_sessions_dir(request)
        session_path = target_dir / f"{session_id}.json"
        if not session_path.is_file():
            raise HTTPException(status_code=404, detail="未找到对应的会话记录。")
        session_path.unlink()
        return {"status": "deleted", "id": session_id}

    @app.post("/api/sessions/{session_id}/title")
    def generate_session_title(session_id: str, body: SessionTitleRequest, request: Request) -> dict[str, Any]:
        _require_access(request)
        _enforce_rate_limit(request)
        if not _SAFE_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail="无效的会话 ID。")
        target_dir = _resolve_sessions_dir(request)
        session_path = target_dir / f"{session_id}.json"
        if not session_path.is_file():
            raise HTTPException(status_code=404, detail="未找到对应的会话记录。")

        data = json.loads(session_path.read_text(encoding="utf-8"))
        if data.get("title_source") == "user":
            return _session_summary(data)
        turns = data.get("turns", []) if isinstance(data.get("turns"), list) else []

        paired_question = ""
        paired_answer = ""
        for idx, turn in enumerate(turns):
            if (
                isinstance(turn, dict)
                and turn.get("role") == "assistant"
                and turn.get("status") == "success"
                and str(turn.get("content", "")).strip()
            ):
                paired_answer = str(turn.get("content", "")).strip()
                if idx > 0 and isinstance(turns[idx - 1], dict) and turns[idx - 1].get("role") == "user":
                    paired_question = str(turns[idx - 1].get("content", "")).strip()
                break

        first_question = next(
            (str(t.get("content", "")).strip() for t in turns if isinstance(t, dict) and t.get("role") == "user" and str(t.get("content", "")).strip()),
            "",
        )
        first_answer = next(
            (str(t.get("content", "")).strip() for t in turns if isinstance(t, dict) and t.get("role") == "assistant" and str(t.get("content", "")).strip()),
            "",
        )
        question = body.question.strip() or paired_question or first_question
        answer = body.answer.strip() or paired_answer or first_answer
        model_id = body.model or data.get("model") or _MODEL_SPECS[0]["id"]
        spec = spec_by_id.get(model_id, _MODEL_SPECS[0])

        raw_title = ""
        if question:
            if title_generator is not None:
                try:
                    raw_title = str(title_generator(question, answer, spec) or "")
                except Exception:  # noqa: BLE001
                    raw_title = ""
            else:
                env_values = _load_env_file(env_file)
                api_key = _resolve_setting(spec["api_key_env"], env_values)
                base_url = _resolve_setting(spec["base_url_env"], env_values, spec["default_base_url"])
                if api_key and base_url:
                    try:
                        raw_title = _generate_title_via_llm(spec, api_key, base_url, question, answer)
                    except Exception:  # noqa: BLE001
                        raw_title = ""

        data["title"] = _clean_generated_title(raw_title, question or str(data.get("title", "新建会话")))
        if raw_title.strip():
            data["title_source"] = "ai"
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        session_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return _session_summary(data)

    @app.post("/api/chat/stream")
    async def chat_stream(body: ChatStreamRequest, request: Request):
        _require_access(request)
        _enforce_rate_limit(request)
        message = body.message.strip()
        if not message:
            raise HTTPException(status_code=400, detail="输入问题不能为空。")

        model_id = body.model or _MODEL_SPECS[0]["id"]
        spec = spec_by_id.get(model_id)
        if spec is None:
            raise HTTPException(status_code=400, detail=f"不支持的模型：{model_id}")

        env_values = _load_env_file(env_file)
        api_key = _resolve_setting(spec["api_key_env"], env_values)
        base_url = _resolve_setting(spec["base_url_env"], env_values, spec["default_base_url"])
        if orchestrator_factory is None and not (api_key and base_url):
            raise HTTPException(status_code=400, detail=f"模型 {model_id} 尚未配置 API Key。")

        async def event_stream():
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

            def push(ev: dict[str, Any]) -> None:
                loop.call_soon_threadsafe(queue.put_nowait, ev)

            def worker() -> None:
                try:
                    local_today = datetime.now().astimezone().strftime("%Y-%m-%d")
                    if orchestrator_factory is not None:
                        orchestrator = orchestrator_factory(spec, catalog, semantic_index, executor)
                        trace = orchestrator.run(
                            message,
                            conversation_history=body.history,
                            current_date=local_today,
                            on_event=push,
                        )
                    else:
                        decider_calls: list[ModelCall] = []
                        sql_calls: list[ModelCall] = []
                        with OpenAI(
                            base_url=base_url,
                            api_key=api_key,
                            max_retries=0,
                            timeout=request_timeout,
                        ) as client:
                            orchestrator = DataAgentOrchestrator(
                                db_path=db_path,
                                catalog=catalog,
                                executor=executor,
                                main_decider=openai_agent_decider(
                                    client,
                                    model_id,
                                    temperature=spec["temperature"],
                                    disable_thinking=spec["disable_thinking"],
                                    reasoning_effort=spec["reasoning_effort"],
                                    rate_limit_retries=spec["rate_limit_retries"],
                                    rate_limit_wait=spec["rate_limit_wait"],
                                    record_call=decider_calls.append,
                                ),
                                sql_generator=openai_generator(
                                    client,
                                    model_id,
                                    temperature=spec["temperature"],
                                    disable_thinking=spec["disable_thinking"],
                                    reasoning_effort=spec["reasoning_effort"],
                                    rate_limit_retries=spec["rate_limit_retries"],
                                    rate_limit_wait=spec["rate_limit_wait"],
                                    record_call=sql_calls.append,
                                ),
                                semantic_index=semantic_index,
                                max_steps=6,
                                repairs=2,
                                decider_calls=decider_calls,
                                sql_calls=sql_calls,
                            )
                            trace = orchestrator.run(
                                message,
                                conversation_history=body.history,
                                current_date=local_today,
                                on_event=push,
                            )
                    try:
                        runs_dir.mkdir(parents=True, exist_ok=True)
                        run_dir = Path(mkdtemp(prefix="web-", dir=runs_dir))
                        (run_dir / "trace.json").write_text(
                            json.dumps({"model": model_id, **trace}, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
                    except OSError:
                        pass
                except Exception:  # noqa: BLE001
                    push({"type": "error", "message": "当前查询暂时未能完成，请稍后重试或调整提问方式。"})
                finally:
                    loop.call_soon_threadsafe(queue.put_nowait, None)

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            while True:
                item = await queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    index_file = static_dir / "index.html"
    if static_dir.is_dir() and index_file.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/")
        def serve_index():
            return FileResponse(index_file)

    return app
