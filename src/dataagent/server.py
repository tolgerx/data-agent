"""FastAPI SSE server for the lightweight interactive DataAgent web demo."""

import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from time import monotonic, time
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from httpx import AsyncClient, Client, Timeout
from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel, Field

from .agent import DataAgentOrchestrator, openai_agent_decider
from .runtime_v2 import DataAgentV2Orchestrator, resolve_runtime_version
from .catalog import Catalog
from .eval_inputs import read_jsonl
from .model import ModelCall, openai_generator
from .semantic_index import SemanticIndex
from .sqlite_query import QueryError, SQLiteQuery


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_VISITOR_ID_RE = re.compile(r"^[a-f0-9]{64}$")
_VISITOR_TTL = 30 * 24 * 60 * 60
_NO_STORE = "no-store"
_LIMIT_MESSAGE = "今日在线体验额度已达上限，请稍后再试或使用离线回放。"


class _ChatStopped(Exception):
    pass


class _WebState:
    """Persist visitor signing and API budgets across process restarts."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, value BLOB NOT NULL)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS quotas (day TEXT, name TEXT, count INTEGER NOT NULL, "
                "PRIMARY KEY (day, name))"
            )
            db.execute(
                "INSERT OR IGNORE INTO secrets VALUES ('visitor', ?)", (secrets.token_bytes(32),)
            )
            self.visitor_key = db.execute("SELECT value FROM secrets WHERE name = 'visitor'").fetchone()[0]

    def connect(self):
        return sqlite3.connect(self.path, timeout=3)

    def reserve(self, name: str, limit: int) -> bool:
        if limit <= 0:
            return True
        day = datetime.now(timezone.utc).date().isoformat()
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM quotas WHERE day < ?", (day,))
            return bool(db.execute(
                "INSERT INTO quotas VALUES (?, ?, 1) ON CONFLICT (day, name) "
                "DO UPDATE SET count = count + 1 WHERE count < ?", (day, name, limit),
            ).rowcount)

    def issue_visitor(self) -> tuple[str, str]:
        visitor = secrets.token_hex(32)
        payload = f"{visitor}.{int(time()) + _VISITOR_TTL}"
        return visitor, f"{payload}.{hmac.new(self.visitor_key, payload.encode(), sha256).hexdigest()}"

    def read_visitor(self, token: str) -> str | None:
        visitor, separator, signed = token.partition(".")
        expiry, _, signature = signed.partition(".")
        if not separator or not _VISITOR_ID_RE.fullmatch(visitor) or not expiry.isascii():
            return None
        if not expiry.isdecimal() or len(expiry) > 12 or int(expiry) <= time():
            return None
        if not _VISITOR_ID_RE.fullmatch(signature):
            return None
        expected = hmac.new(self.visitor_key, f"{visitor}.{expiry}".encode(), sha256).hexdigest()
        return visitor if hmac.compare_digest(signature, expected) else None


def _write_session(path: Path, serialized: str) -> None:
    temp_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False,
        ) as temporary:
            temp_path = Path(temporary.name)
            temporary.write(serialized)
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _serialize_session(data: dict) -> str:
    serialized = json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n"
    if len(serialized.encode("utf-8")) > 256 * 1024:
        raise HTTPException(status_code=413, detail="当前会话内容超出 256 KB 上限，建议新建会话继续。")
    return serialized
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
)


class ChatStreamRequest(BaseModel):
    message: str
    model: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)
    run_id: str | None = None


class SessionUpsertRequest(BaseModel):
    title: str
    model: str | None = None
    turns: list[dict[str, Any]] = Field(default_factory=list)
    is_replay: bool = False
    revision: int = Field(default=0, ge=0)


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
    before_request=None,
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

    hooks = {"request": [before_request]} if before_request is not None else None
    with Client(timeout=timeout, event_hooks=hooks) as http_client:
        with OpenAI(
            base_url=base_url, api_key=api_key, max_retries=0, timeout=timeout, http_client=http_client,
        ) as client:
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
        "revision": data.get("revision", 0),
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
    runtime_version: str = "auto",
    orchestrator_factory=None,
    title_generator=None,
) -> FastAPI:
    catalog = Catalog.load(catalog_path)
    effective_runtime = resolve_runtime_version(catalog, runtime_version)
    semantic_index = SemanticIndex(catalog, db_path)
    executor = SQLiteQuery(db_path, catalog, timeout_seconds=query_timeout)
    spec_by_id = {spec["id"]: spec for spec in _MODEL_SPECS}
    rate_lock = threading.Lock()
    rate_buckets: dict[str, list[float]] = {}
    read_buckets: dict[str, list[float]] = {}
    write_buckets: dict[str, list[float]] = {}
    public_origin = os.getenv("DATAAGENT_PUBLIC_ORIGIN", "").rstrip("/")
    state_root = Path(os.getenv("DATAAGENT_WEB_STATE_DIR", str(sessions_dir))) / "v2"
    web_state = _WebState(state_root / "web-state.sqlite")
    history_root = state_root / "sessions"
    if os.getenv("DATAAGENT_WEB_STATE_DIR"):
        runs_dir = state_root / "runs"
    title_in_progress: set[Path] = set()
    live_jobs: dict[str, tuple[str, threading.Event]] = {}
    provider_status: dict[str, dict[str, str]] = {}
    chat_lock = threading.Lock()
    sessions_lock = threading.Lock()
    active_chats = 0
    active_chats_by_ip: dict[str, int] = {}
    active_requests_by_ip: dict[str, int] = {}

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

    def _int_setting(name: str, default: int) -> int:
        env_values = _load_env_file(env_file)
        raw = _resolve_setting(name, env_values, str(default))
        try:
            value = int(str(raw).strip())
        except ValueError:
            return default
        return max(value, 0)

    def _client_ip(request: Request) -> str:
        real_ip = request.headers.get("X-Real-IP", "").strip()
        if real_ip:
            return real_ip
        return request.client.host if request.client else "unknown"

    def _check_sliding_window(
        buckets: dict[str, list[float]],
        key: str,
        limit: int,
        *,
        detail: str,
        window: float = 60.0,
    ) -> None:
        if limit <= 0:
            return
        now = monotonic()
        cutoff = now - window
        with rate_lock:
            if len(buckets) > 1000:
                expired = [
                    k for k, timestamps in buckets.items() if not any(ts > cutoff for ts in timestamps)
                ]
                for k in expired:
                    buckets.pop(k, None)
            recent = [ts for ts in buckets.get(key, []) if ts > cutoff]
            if len(recent) >= limit:
                buckets[key] = recent
                raise HTTPException(status_code=429, detail=detail)
            recent.append(now)
            buckets[key] = recent

    def _enforce_rate_limit(request: Request) -> None:
        client_ip = _client_ip(request)
        _check_sliding_window(
            rate_buckets,
            client_ip,
            _int_setting("RATE_LIMIT_RPM", 20),
            detail="请求过于频繁，请稍后再试。",
        )
        global_rpm = _int_setting("GLOBAL_RATE_LIMIT_RPM", 0)
        if global_rpm > 0:
            _check_sliding_window(
                rate_buckets,
                "__global__",
                global_rpm,
                detail="当前并发访问较多，请稍后再试。",
            )
        if not web_state.reserve("requests", _int_setting("DAILY_LLM_LIMIT", 0)):
            raise HTTPException(status_code=429, detail=_LIMIT_MESSAGE)

    def _reserve_model_call() -> None:
        if not web_state.reserve("provider_requests", _int_setting("DAILY_MODEL_CALL_LIMIT", 300)):
            raise _ChatStopped(_LIMIT_MESSAGE)

    def _enforce_write_rate_limit(request: Request) -> None:
        limit = _int_setting("WRITE_RATE_LIMIT_RPM", 60)
        if limit <= 0:
            return
        _check_sliding_window(
            write_buckets,
            _client_ip(request),
            limit,
            detail=f"操作过于频繁（每分钟最多 {limit} 次），请稍后再试。",
        )

    def _visitor(request: Request, response: Response | None = None) -> str:
        secure = public_origin.startswith("https://") or request.url.scheme == "https"
        cookie = "__Host-dataagent-visitor" if secure else "dataagent-visitor"
        visitor = web_state.read_visitor(request.cookies.get(cookie, ""))
        if visitor is not None:
            return visitor
        if response is None or request.headers.get("sec-fetch-site") in ("same-site", "cross-site"):
            raise HTTPException(status_code=403, detail="访客会话已过期，请刷新页面后重试。")
        visitor, token = web_state.issue_visitor()
        response.set_cookie(
            cookie, token, max_age=_VISITOR_TTL, httponly=True, secure=secure, samesite="strict",
        )
        return visitor

    def _session_path(session_id: str, request: Request) -> Path:
        if not _SAFE_ID_RE.fullmatch(session_id):
            raise HTTPException(status_code=400, detail="无效的会话 ID。")
        return history_root / _visitor(request) / f"{session_id}.json"

    def _load_session(path: Path) -> dict:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="未找到对应的会话记录。") from error

    def _ensure_history_directory(path: Path) -> None:
        if path.is_dir():
            return
        history_root.mkdir(mode=0o700, exist_ok=True)
        directories = [item for item in history_root.iterdir() if item.is_dir()]
        cutoff = time() - _VISITOR_TTL
        for directory in directories:
            last_write = max([directory.stat().st_mtime, *(p.stat().st_mtime for p in directory.glob("*.json"))])
            if last_write < cutoff:
                shutil.rmtree(directory)
        limit = _int_setting("MAX_VISITOR_DIRS", 200)
        if limit and sum(item.is_dir() for item in history_root.iterdir()) >= limit:
            raise HTTPException(status_code=429, detail="在线历史存储已满，请稍后重试。")
        path.mkdir(mode=0o700)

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
                "last_provider_result": provider_status.get(spec["id"]),
            })
        return items

    app = FastAPI(
        title="DataAgent API",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    class _IpTrafficGuardMiddleware:
        def __init__(self, asgi_app):
            self.app = asgi_app

        async def __call__(self, scope, receive, send):
            if scope.get("type") != "http":
                await self.app(scope, receive, send)
                return

            real_ip = ""
            for key, value in scope.get("headers") or ():
                if key.lower() == b"x-real-ip":
                    real_ip = value.decode("latin-1").strip()
                    break
            client_ip = real_ip or ((scope.get("client") or ("unknown", 0))[0] or "unknown")
            path = scope.get("path", "")
            if path.startswith("/api/"):
                original_send = send

                async def send_no_store(message):
                    if message["type"] == "http.response.start":
                        headers = [(k, v) for k, v in message["headers"] if k.lower() != b"cache-control"]
                        message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
                    await original_send(message)

                send = send_no_store
            method = (scope.get("method") or "GET").upper()
            if path.startswith("/api/") and method in ("POST", "PUT", "PATCH", "DELETE"):
                request = Request(scope)
                origin = request.headers.get("origin")
                expected_origin = public_origin or f"{request.url.scheme}://{request.url.netloc}"
                if (origin is not None and origin != expected_origin) or (
                    origin is None and request.headers.get("sec-fetch-site") in ("same-site", "cross-site")
                ):
                    response = JSONResponse(status_code=403, content={"detail": "请求来源无效。"})
                    await response(scope, receive, send)
                    return

            if path == "/api/health" and not real_ip and client_ip in ("127.0.0.1", "::1", "localhost"):
                await self.app(scope, receive, send)
                return

            if method in ("GET", "HEAD"):
                read_rpm = _int_setting("READ_RATE_LIMIT_RPM", 180)
                if read_rpm > 0:
                    try:
                        _check_sliding_window(
                            read_buckets,
                            client_ip,
                            read_rpm,
                            detail="请求过于频繁，请稍后再试。",
                        )
                    except HTTPException as exc:
                        resp = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
                        await resp(scope, receive, send)
                        return

            max_per_ip_req = _int_setting("MAX_CONCURRENT_PER_IP_REQUESTS", 12)
            acquired = False
            if max_per_ip_req > 0:
                with chat_lock:
                    current = active_requests_by_ip.get(client_ip, 0)
                    if current < max_per_ip_req:
                        active_requests_by_ip[client_ip] = current + 1
                        acquired = True
                if not acquired:
                    resp = JSONResponse(status_code=429, content={"detail": "当前连接数过多，请稍后再试。"})
                    await resp(scope, receive, send)
                    return

            try:
                await self.app(scope, receive, send)
            finally:
                if acquired:
                    with chat_lock:
                        rem = active_requests_by_ip.get(client_ip, 0) - 1
                        if rem > 0:
                            active_requests_by_ip[client_ip] = rem
                        else:
                            active_requests_by_ip.pop(client_ip, None)

    app.add_middleware(_IpTrafficGuardMiddleware)

    @app.get("/api/health")
    def health(request: Request, response: Response) -> dict[str, Any]:
        ready = True
        try:
            first_table = next(iter(catalog.tables)).replace('"', '""')
            executor.execute(f'SELECT 1 FROM "{first_table}" LIMIT 1')
            with closing(web_state.connect()) as database:
                database.execute("SELECT count(*) FROM quotas").fetchone()
        except (QueryError, sqlite3.Error, StopIteration):
            ready = False
            response.status_code = 503
        if ready and request.headers.get("X-DataAgent-Startup") == "1":
            _visitor(request, response)
        models = list_models()
        available_ids = [item["id"] for item in models if item["available"]]
        replay_count = 0
        if cases_path.is_file():
            for row in read_jsonl(cases_path):
                cid = row.get("id", "")
                if _SAFE_ID_RE.fullmatch(cid) and (replay_dir / f"{cid}.trace.json").is_file():
                    replay_count += 1
        return {
            "status": "ok" if ready else "unavailable",
            "catalog_version": catalog.version,
            "runtime_version": effective_runtime,
            "diagnostics_version": effective_runtime,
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
    def list_sessions(request: Request, response: Response) -> dict[str, Any]:
        _require_access(request)
        directory = history_root / _visitor(request, response)
        cutoff = time() - _VISITOR_TTL
        summaries = []
        with sessions_lock:
            for path in directory.glob("*.json"):
                if path.stat().st_mtime >= cutoff:
                    summaries.append(_session_summary(_load_session(path)))
        summaries.sort(key=lambda item: item["updated_at"], reverse=True)
        return {"sessions": summaries}

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str, request: Request) -> dict[str, Any]:
        _require_access(request)
        path = _session_path(session_id, request)
        with sessions_lock:
            return _load_session(path)

    @app.put("/api/sessions/{session_id}")
    def upsert_session(session_id: str, body: SessionUpsertRequest, request: Request) -> dict[str, Any]:
        _require_access(request)
        _enforce_write_rate_limit(request)
        path = _session_path(session_id, request)
        if len(body.turns) > 80:
            raise HTTPException(status_code=400, detail="当前会话已达上限（最多 80 轮），建议新建会话继续。")
        if any(t.get("role") not in ("user", "assistant") or not isinstance(t.get("content"), str)
               for t in body.turns):
            raise HTTPException(status_code=400, detail="会话消息格式无效。")
        with sessions_lock:
            existing = _load_session(path) if path.is_file() else None
            if (existing or {}).get("revision", 0) != body.revision:
                raise HTTPException(status_code=409, detail="这段历史已有更新，请重新打开后再继续。")
            now = datetime.now(timezone.utc).isoformat()
            record = {
                **(existing or {}),
                "id": session_id,
                "updated_at": now,
                "model": body.model,
                "turns": body.turns,
                "is_replay": body.is_replay,
                "revision": body.revision + 1,
            }
            if existing is None:
                record.update(
                    title=body.title.strip()[:80] or "新对话", title_source="auto", created_at=now,
                )
            try:
                serialized = _serialize_session(record)
            except ValueError as error:
                raise HTTPException(status_code=400, detail="会话内容格式无效。") from error
            _ensure_history_directory(path.parent)
            if existing is None and sum(1 for _ in path.parent.glob("*.json")) >= 50:
                raise HTTPException(status_code=429, detail="历史会话已达上限（最多 50 个）。")
            _write_session(path, serialized)
            return record

    @app.patch("/api/sessions/{session_id}")
    def rename_session(session_id: str, body: SessionRenameRequest, request: Request) -> dict[str, Any]:
        _require_access(request)
        _enforce_write_rate_limit(request)
        path = _session_path(session_id, request)
        title = body.title.strip()[:80]
        if not title:
            raise HTTPException(status_code=400, detail="会话标题不能为空。")
        with sessions_lock:
            data = _load_session(path)
            data.update(title=title, title_source="user", updated_at=datetime.now(timezone.utc).isoformat())
            _write_session(path, _serialize_session(data))
            return _session_summary(data)

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str, request: Request) -> dict[str, Any]:
        _require_access(request)
        _enforce_write_rate_limit(request)
        path = _session_path(session_id, request)
        with sessions_lock:
            try:
                path.unlink()
            except FileNotFoundError as error:
                raise HTTPException(status_code=404, detail="未找到对应的会话记录。") from error
            if not any(path.parent.iterdir()):
                path.parent.rmdir()
        return {"status": "deleted", "id": session_id}

    @app.post("/api/sessions/{session_id}/title")
    def generate_session_title(session_id: str, body: SessionTitleRequest, request: Request) -> dict[str, Any]:
        _require_access(request)
        path = _session_path(session_id, request)
        with sessions_lock:
            snapshot = _load_session(path)
            if snapshot["title_source"] != "auto" or path in title_in_progress:
                return _session_summary(snapshot)
            title_in_progress.add(path)

        try:
            _enforce_rate_limit(request)
            turns = snapshot["turns"]
            question = next((t["content"] for t in turns if t["role"] == "user"), body.question)[:2000]
            answer = next(
                (t["content"] for t in turns if t["role"] == "assistant" and t.get("status") == "success"),
                "",
            )[:240]
            spec = spec_by_id.get(snapshot.get("model")) or _MODEL_SPECS[0]
            raw_title = ""
            if question:
                try:
                    if title_generator is not None:
                        raw_title = str(title_generator(question, answer, spec) or "")
                    else:
                        env_values = _load_env_file(env_file)
                        api_key = _resolve_setting(spec["api_key_env"], env_values)
                        base_url = _resolve_setting(spec["base_url_env"], env_values, spec["default_base_url"])
                        if api_key and base_url:
                            raw_title = _generate_title_via_llm(
                                spec, api_key, base_url, question, answer,
                                before_request=lambda _request: _reserve_model_call(),
                            )
                except Exception:
                    pass
            with sessions_lock:
                data = _load_session(path)
                if data["created_at"] != snapshot["created_at"] or data["title_source"] != "auto":
                    return _session_summary(data)
                if raw_title.strip():
                    data.update(title=_clean_generated_title(raw_title, question), title_source="ai")
                    _write_session(path, _serialize_session(data))
                return _session_summary(data)
        finally:
            with sessions_lock:
                title_in_progress.remove(path)

    @app.post("/api/chat/{run_id}/cancel", status_code=204)
    def cancel_chat(run_id: str, request: Request) -> Response:
        _require_access(request)
        _enforce_write_rate_limit(request)
        visitor = _visitor(request)
        with chat_lock:
            job = live_jobs.get(run_id)
            if job is None or job[0] != visitor:
                raise HTTPException(status_code=404, detail="未找到正在运行的查询。")
            job[1].set()
        return Response(status_code=204)

    @app.post("/api/chat/stream")
    async def chat_stream(body: ChatStreamRequest, request: Request):
        nonlocal active_chats
        _require_access(request)
        message = body.message.strip()
        if not 1 <= len(message) <= 2000:
            raise HTTPException(status_code=400, detail="请输入 1–2000 个字符的业务问题。")
        model_id = body.model or _MODEL_SPECS[0]["id"]
        spec = spec_by_id.get(model_id)
        if spec is None:
            raise HTTPException(status_code=400, detail="不支持的模型。")
        env_values = _load_env_file(env_file)
        api_key = _resolve_setting(spec["api_key_env"], env_values)
        base_url = _resolve_setting(spec["base_url_env"], env_values, spec["default_base_url"])
        if orchestrator_factory is None and not (api_key and base_url):
            raise HTTPException(status_code=503, detail="所选模型当前未配置。")

        cookie_response = Response()
        visitor = _visitor(request, cookie_response)
        run_id = body.run_id or secrets.token_hex(16)
        if not _SAFE_ID_RE.fullmatch(run_id):
            raise HTTPException(status_code=400, detail="无效的查询标识。")
        stopped = threading.Event()
        client_ip = _client_ip(request)
        per_ip_conc = _int_setting("MAX_CONCURRENT_CHATS_PER_IP", 1)
        max_conc = _int_setting("MAX_CONCURRENT_CHATS", 4)
        with chat_lock:
            ip_active = active_chats_by_ip.get(client_ip, 0)
            if run_id in live_jobs or (per_ip_conc > 0 and ip_active >= per_ip_conc):
                raise HTTPException(status_code=429, detail="已有查询正在进行，请等待完成后继续。")
            if max_conc > 0 and active_chats >= max_conc:
                raise HTTPException(status_code=503, detail="当前并发查询较多，请稍后再试。")
            active_chats += 1
            active_chats_by_ip[client_ip] = ip_active + 1
            live_jobs[run_id] = (visitor, stopped)

        def release_slot() -> None:
            nonlocal active_chats
            with chat_lock:
                active_chats -= 1
                live_jobs.pop(run_id, None)
                remaining = active_chats_by_ip[client_ip] - 1
                if remaining:
                    active_chats_by_ip[client_ip] = remaining
                else:
                    active_chats_by_ip.pop(client_ip)

        try:
            await asyncio.to_thread(_enforce_rate_limit, request)
        except BaseException:
            release_slot()
            raise

        history = []
        for item in body.history[-20:]:
            role, content = item.get("role"), item.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                continue
            entry: dict[str, Any] = {"role": role, "content": content[:4000]}
            context = item.get("query_context")
            if role == "assistant" and isinstance(context, dict):
                entry["query_context"] = {
                    key: [value[:300] for value in context[key][:4] if isinstance(value, str)]
                    for key in ("sub_questions", "metrics", "values")
                    if isinstance(context.get(key), list)
                }
            history.append(entry)

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        deadline = monotonic() + max(1, _int_setting("CHAT_TIMEOUT_SECONDS", 120))
        max_calls = max(1, _int_setting("MAX_MODEL_CALLS_PER_CHAT", 12))
        max_tokens = max(1, _int_setting("MAX_MODEL_OUTPUT_TOKENS", 4096))
        calls_used = 0
        stop_reason = ""

        def check_running() -> None:
            if stop_reason:
                raise _ChatStopped(stop_reason)
            if monotonic() >= deadline:
                raise _ChatStopped("查询已超时，请缩小问题范围后重试。")
            if stopped.is_set():
                raise _ChatStopped("已停止查询。")

        def before_request(_request) -> None:
            nonlocal calls_used, stop_reason
            try:
                check_running()
                if calls_used >= max_calls:
                    raise _ChatStopped("本次查询已达到模型调用上限，请拆分问题后重试。")
                _reserve_model_call()
                calls_used += 1
            except _ChatStopped as error:
                stop_reason = str(error)
                raise

        async def reserve_upstream(request) -> None:
            await asyncio.to_thread(before_request, request)

        def mark_provider_result(outcome: str) -> None:
            with chat_lock:
                provider_status[model_id] = {
                    "status": outcome, "checked_at": datetime.now(timezone.utc).isoformat(),
                }

        def post(event: dict[str, Any] | None) -> None:
            if not loop.is_closed():
                loop.call_soon_threadsafe(queue.put_nowait, event)

        def on_event(event: dict[str, Any]) -> None:
            check_running()
            if event["type"] == "step" and event.get("action") == "answer":
                post({**event, "decision": {"action": "answer"}})
            elif event["type"] != "done":
                post(event)

        def run_chat() -> dict:
            today = datetime.now().astimezone().date().isoformat()
            if orchestrator_factory is not None:
                return orchestrator_factory(spec, catalog, semantic_index, executor).run(
                    message, conversation_history=history, current_date=today, on_event=on_event,
                )

            decider_calls: list[ModelCall] = []
            sql_calls: list[ModelCall] = []
            http_client = AsyncClient(event_hooks={"request": [reserve_upstream]})
            client = AsyncOpenAI(
                base_url=base_url, api_key=api_key, max_retries=0, http_client=http_client,
            )

            def complete(**kwargs):
                check_running()
                prompt_bytes = len(json.dumps(kwargs["messages"], ensure_ascii=False).encode("utf-8"))
                if prompt_bytes > 192 * 1024:
                    raise _ChatStopped("对话上下文过长，请新建会话后重试。")
                timeout = min(request_timeout, 30.0, max(0.1, deadline - monotonic()))
                future = asyncio.run_coroutine_threadsafe(
                    client.chat.completions.create(
                        **kwargs, max_tokens=max_tokens,
                        timeout=Timeout(timeout, connect=min(timeout, 5.0)),
                    ), loop,
                )
                try:
                    while True:
                        check_running()
                        try:
                            response = future.result(timeout=0.2)
                            break
                        except FutureTimeout:
                            if future.done():
                                response = future.result()
                                break
                except _ChatStopped:
                    future.cancel()
                    raise
                except Exception:
                    check_running()
                    mark_provider_result("error")
                    raise
                mark_provider_result("ok")
                check_running()
                return response

            bounded_client = SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=complete)),
            )
            model_options = dict(
                temperature=spec["temperature"],
                disable_thinking=spec["disable_thinking"],
                reasoning_effort=spec["reasoning_effort"],
                rate_limit_retries=0,
            )
            try:
                orchestrator_cls = DataAgentV2Orchestrator if effective_runtime == "v2" else DataAgentOrchestrator
                orchestrator = orchestrator_cls(
                    db_path=db_path,
                    catalog=catalog,
                    executor=executor,
                    main_decider=openai_agent_decider(
                        bounded_client, model_id, **model_options, record_call=decider_calls.append,
                    ),
                    sql_generator=openai_generator(
                        bounded_client, model_id, **model_options, record_call=sql_calls.append,
                    ),
                    semantic_index=semantic_index,
                    max_steps=6,
                    repairs=2,
                    decider_calls=decider_calls,
                    sql_calls=sql_calls,
                )
                return orchestrator.run(
                    message, conversation_history=history, current_date=today, on_event=on_event,
                )
            finally:
                if not loop.is_closed():
                    close = asyncio.run_coroutine_threadsafe(client.close(), loop)
                    try:
                        close.result(timeout=3)
                    except FutureTimeout:
                        close.cancel()

        def worker() -> None:
            try:
                check_running()
                trace = run_chat()
                check_running()
                if trace.get("status") == "success":
                    latest_runs = {run["sub_question"]: run for run in trace["subagent_runs"]}
                    verified = [
                        run for run in latest_runs.values()
                        if run.get("status") == "success" and isinstance(run.get("result"), dict)
                        and not run["result"].get("truncated")
                    ]
                    if not verified or len(verified) != len(latest_runs) or not trace["message"].strip():
                        trace = {
                            **trace, "status": "failed", "follow_ups": [],
                            "message": "本次未能取得完整查询结果，请缩小问题范围或稍后重试。",
                        }
                        trace["steps"] = [
                            step for step in trace["steps"]
                            if not isinstance(step.get("decision"), dict) or step["decision"].get("action") != "answer"
                        ]
                post({"type": "done", "trace": trace})
                retention = _int_setting("WEB_TRACE_RETENTION_HOURS", 0)
                if retention:
                    with sessions_lock:
                        runs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                        cutoff = time() - retention * 3600
                        previous = sorted(
                            (item for item in runs_dir.glob("web-*") if item.is_dir()),
                            key=lambda item: item.stat().st_mtime, reverse=True,
                        )
                        for index, directory in enumerate(previous):
                            if index >= 99 or directory.stat().st_mtime < cutoff:
                                shutil.rmtree(directory, ignore_errors=True)
                        trace_dir = Path(mkdtemp(prefix="web-", dir=runs_dir))
                        _write_session(trace_dir / "trace.json", json.dumps(trace, ensure_ascii=False))
            except _ChatStopped as error:
                post({"type": "error", "message": str(error)})
            except Exception:
                post({"type": "error", "message": "当前查询暂时未能完成，请稍后重试或调整提问方式。"})
            finally:
                release_slot()
                post(None)

        try:
            threading.Thread(target=worker, daemon=True).start()
        except Exception:
            release_slot()
            raise

        async def event_stream():
            try:
                while True:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        item = {"type": "error", "message": "查询已超时，请缩小问题范围后重试。"}
                    else:
                        try:
                            item = await asyncio.wait_for(queue.get(), timeout=min(10, remaining))
                        except asyncio.TimeoutError:
                            yield ": keep-alive\n\n"
                            continue
                    if item is None:
                        return
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                    if item["type"] in ("done", "error"):
                        return
            finally:
                stopped.set()

        headers = {"Cache-Control": _NO_STORE, "X-Accel-Buffering": "no"}
        if "set-cookie" in cookie_response.headers:
            headers["Set-Cookie"] = cookie_response.headers["set-cookie"]
        return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)

    index_file = static_dir / "index.html"
    if static_dir.is_dir() and index_file.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/")
        def serve_index():
            return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

        for _fav_name, _fav_mime in (
            ("favicon.svg", "image/svg+xml"),
            ("favicon-32x32.png", "image/png"),
            ("favicon.ico", "image/x-icon"),
            ("apple-touch-icon.png", "image/png"),
        ):
            _fav_path = static_dir / _fav_name
            if _fav_path.is_file():
                def _make_fav_handler(p: Path, mt: str):
                    def _serve_fav():
                        return FileResponse(p, media_type=mt, headers={"Cache-Control": "public, max-age=86400"})
                    return _serve_fav
                app.add_api_route(f"/{_fav_name}", _make_fav_handler(_fav_path, _fav_mime), methods=["GET"])

    return app
