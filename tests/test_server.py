import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from src.dataagent.agent import DataAgentOrchestrator
from src.dataagent.server import create_app
from tests.test_agent import OLIST_CATALOG, create_agent_test_db


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.root / "olist.sqlite"
        create_agent_test_db(self.db)
        self.env_file = self.root / ".env"
        self.env_file.write_text(
            "LLM_BASE_URL=https://api.deepseek.com\n"
            "LLM_API_KEY=secret-test-key-should-never-leak\n"
            "GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/\n"
            "GEMINI_API_KEY=\n",
            encoding="utf-8",
        )
        self.cases_file = self.root / "cases.jsonl"
        self.cases_file.write_text(
            json.dumps({
                "id": "case_01",
                "type": "single_step",
                "expected_behavior": "execute",
                "question": "商品成交额？",
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        self.replay_dir = self.root / "replay"
        self.replay_dir.mkdir()
        (self.replay_dir / "case_01.trace.json").write_text(
            json.dumps({"id": "case_01", "status": "success", "message": "150.0"}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.seen_histories = []

        def mock_factory(_spec, catalog, semantic_index, executor):
            decisions = [
                {"action": "run_sql", "sub_question": "统计已交付订单的商品成交额"},
                {"action": "answer", "message": "商品成交额为 150.0 BRL。"},
            ]
            sql = (
                "SELECT ROUND(COALESCE(SUM(oi.price), 0), 2) AS gmv "
                "FROM orders o LEFT JOIN order_items oi ON oi.order_id = o.order_id "
                "WHERE o.order_status = 'delivered'"
            )

            def decider(payload):
                self.seen_histories.append(payload.get("conversation_history", []))
                return decisions.pop(0)

            return DataAgentOrchestrator(
                db_path=self.db,
                catalog=catalog,
                executor=executor,
                main_decider=decider,
                sql_generator=lambda *_args, **_kwargs: {"action": "sql", "sql": sql},
                semantic_index=semantic_index,
            )

        self.app = create_app(
            self.db,
            OLIST_CATALOG,
            env_file=self.env_file,
            cases_path=self.cases_file,
            replay_dir=self.replay_dir,
            static_dir=self.root / "missing_static",
            runs_dir=self.root / "runs",
            sessions_dir=self.root / "sessions",
            orchestrator_factory=mock_factory,
        )
        self.client = TestClient(self.app)

    def test_health_and_catalog_never_leak_api_keys(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertNotIn("secret-test-key-should-never-leak", resp.text)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["replay_count"], 1)
        self.assertEqual([m["id"] for m in body["models"]], ["deepseek-flash", "deepseek-v4-pro", "gemini-3.5-flash-lite"])

        cat = self.client.get("/api/catalog")
        self.assertEqual(cat.status_code, 200)
        self.assertGreaterEqual(len(cat.json()["metrics"]), 5)

    def test_replay_endpoints_and_path_traversal_guard(self):
        listing = self.client.get("/api/replay/cases")
        self.assertEqual(listing.status_code, 200)
        self.assertTrue(listing.json()["cases"][0]["has_trace"])

        detail = self.client.get("/api/replay/cases/case_01")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["id"], "case_01")

        bad = self.client.get("/api/replay/cases/..secret")
        self.assertEqual(bad.status_code, 400)

        missing = self.client.get("/api/replay/cases/case_99")
        self.assertEqual(missing.status_code, 404)

    def test_chat_stream_emits_sse_events_and_forwards_history(self):
        history = [
            {"role": "user", "content": "销售额是多少？"},
            {"role": "assistant", "content": "商品成交额还是已交付实付总额？"},
        ]
        with self.client.stream(
            "POST",
            "/api/chat/stream",
            json={"message": "按商品成交额", "model": "deepseek-flash", "history": history},
        ) as resp:
            self.assertEqual(resp.status_code, 200)
            events = []
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))

        self.assertEqual([e["type"] for e in events], ["retrieval", "step", "subagent", "step", "done"])
        self.assertEqual(events[-1]["trace"]["status"], "success")
        self.assertEqual(events[-1]["trace"]["subagent_runs"][0]["result"]["rows"], [[150.0]])
        self.assertEqual(self.seen_histories[0], history)

    def test_session_persistence_crud_and_path_traversal_guard(self):
        empty = self.client.get("/api/sessions")
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json()["sessions"], [])

        s1 = self.client.put(
            "/api/sessions/sess_001",
            json={
                "title": "圣保罗州成交额查询",
                "model": "deepseek-flash",
                "turns": [
                    {"id": "u-1", "role": "user", "content": "成交额多少？", "steps": []},
                    {"id": "a-1", "role": "assistant", "content": "150.0 BRL", "status": "success", "steps": []},
                ],
            },
        )
        self.assertEqual(s1.status_code, 200)
        self.assertEqual(s1.json()["title"], "圣保罗州成交额查询")

        s2 = self.client.put(
            "/api/sessions/sess_002",
            json={
                "title": "   ",
                "model": "deepseek-v4-pro",
                "turns": [{"id": "u-2", "role": "user", "content": "订单数", "steps": []}],
            },
        )
        self.assertEqual(s2.status_code, 200)
        self.assertEqual(s2.json()["title"], "新对话")

        listing = self.client.get("/api/sessions")
        self.assertEqual(listing.status_code, 200)
        sessions = listing.json()["sessions"]
        self.assertEqual([s["id"] for s in sessions], ["sess_002", "sess_001"])
        self.assertEqual(sessions[0]["turn_count"], 1)
        self.assertEqual(sessions[1]["turn_count"], 2)

        detail = self.client.get("/api/sessions/sess_001")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(len(detail.json()["turns"]), 2)

        renamed = self.client.patch("/api/sessions/sess_001", json={"title": "圣保罗 GMV 核查"})
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title"], "圣保罗 GMV 核查")

        blank_rename = self.client.patch("/api/sessions/sess_001", json={"title": "   "})
        self.assertEqual(blank_rename.status_code, 400)

        deleted = self.client.delete("/api/sessions/sess_002")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["status"], "deleted")

        after_delete = self.client.get("/api/sessions")
        self.assertEqual([s["id"] for s in after_delete.json()["sessions"]], ["sess_001"])

        self.assertEqual(self.client.get("/api/sessions/..secret").status_code, 400)
        self.assertEqual(self.client.put("/api/sessions/..secret", json={"title": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/api/sessions/missing_sess").status_code, 404)
        self.assertEqual(self.client.delete("/api/sessions/missing_sess").status_code, 404)

    def test_session_ai_title_generation_and_guards(self):
        seen_calls = []

        def fake_title_gen(question, answer, spec):
            seen_calls.append((question, answer, spec["id"]))
            return "「2018 上半年 SP 与 RJ 客单价对比」\n说明：多指标比较"

        app = create_app(
            self.db,
            OLIST_CATALOG,
            env_file=self.env_file,
            cases_path=self.cases_file,
            replay_dir=self.replay_dir,
            static_dir=self.root / "missing_static",
            runs_dir=self.root / "runs",
            sessions_dir=self.root / "sessions",
            title_generator=fake_title_gen,
        )
        client = TestClient(app)

        put_resp = client.put(
            "/api/sessions/sess_title",
            json={
                "title": "请分别统计 2018 年上半年圣保罗州与里约热内卢州...",
                "model": "deepseek-flash",
                "turns": [
                    {"id": "u-1", "role": "user", "content": "对比 SP 与 RJ 上半年客单价", "steps": []},
                    {"id": "a-1", "role": "assistant", "content": "RJ 客单价更高。", "status": "success", "steps": []},
                ],
            },
        )
        self.assertEqual(put_resp.status_code, 200)

        title_resp = client.post("/api/sessions/sess_title/title", json={})
        self.assertEqual(title_resp.status_code, 200)
        self.assertEqual(title_resp.json()["title"], "2018 上半年 SP 与 RJ 客单价对比")
        self.assertEqual(title_resp.json()["title_source"], "ai")
        self.assertEqual(seen_calls[0][2], "deepseek-flash")

        # Subsequent PUT with truncated prompt must preserve the AI title
        put_followup = client.put(
            "/api/sessions/sess_title",
            json={
                "title": "请分别统计 2018 年上半年圣保罗州与里约热内卢州...",
                "model": "deepseek-flash",
                "turns": [
                    {"id": "u-1", "role": "user", "content": "对比 SP 与 RJ 上半年客单价", "steps": []},
                ],
            },
        )
        self.assertEqual(put_followup.status_code, 200)
        self.assertEqual(put_followup.json()["title"], "2018 上半年 SP 与 RJ 客单价对比")
        self.assertEqual(put_followup.json()["title_source"], "ai")

        # Manual rename locks title_source='user' and prevents AI overwrite
        renamed = client.patch("/api/sessions/sess_title", json={"title": "手动固定标题"})
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["title_source"], "user")
        locked_title = client.post("/api/sessions/sess_title/title", json={"question": "新问题"})
        self.assertEqual(locked_title.status_code, 200)
        self.assertEqual(locked_title.json()["title"], "手动固定标题")

        persisted = client.get("/api/sessions/sess_title")
        self.assertEqual(persisted.status_code, 200)
        self.assertEqual(persisted.json()["title"], "手动固定标题")

        self.assertEqual(client.post("/api/sessions/..secret/title", json={}).status_code, 400)
        self.assertEqual(client.post("/api/sessions/missing_sess/title", json={}).status_code, 404)

    def test_access_code_auth_client_isolation_and_rate_limit(self):
        guarded_env = self.root / "guarded.env"
        guarded_env.write_text(
            "LLM_BASE_URL=https://api.deepseek.com\n"
            "LLM_API_KEY=secret-test-key\n"
            "DEMO_ACCESS_CODE=thesis-secret-2026\n"
            "RATE_LIMIT_RPM=1\n",
            encoding="utf-8",
        )

        def mock_factory(_spec, catalog, semantic_index, executor):
            decisions = [{"action": "chat", "message": "ok", "follow_ups": []}]
            return DataAgentOrchestrator(
                db_path=self.db,
                catalog=catalog,
                executor=executor,
                main_decider=lambda _p: decisions.pop(0),
                sql_generator=lambda *_a, **_k: {"action": "sql", "sql": "SELECT 1"},
                semantic_index=semantic_index,
            )

        app = create_app(
            self.db,
            OLIST_CATALOG,
            env_file=guarded_env,
            cases_path=self.cases_file,
            replay_dir=self.replay_dir,
            static_dir=self.root / "missing_static",
            runs_dir=self.root / "runs",
            sessions_dir=self.root / "sessions",
            orchestrator_factory=mock_factory,
        )
        client = TestClient(app)

        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["auth_required"])
        self.assertNotIn("thesis-secret-2026", health.text)

        self.assertEqual(client.get("/api/auth/verify").status_code, 401)
        self.assertEqual(client.get("/api/sessions", headers={"X-Access-Code": "wrong"}).status_code, 401)

        auth_headers = {"X-Access-Code": "thesis-secret-2026"}
        self.assertEqual(client.get("/api/auth/verify", headers=auth_headers).status_code, 200)

        # Client isolation via X-Client-Id
        self.assertEqual(
            client.get("/api/sessions", headers={**auth_headers, "X-Client-Id": "../escape"}).status_code,
            400,
        )
        client.put(
            "/api/sessions/sess_a",
            headers={**auth_headers, "X-Client-Id": "visitor_a"},
            json={"title": "A 访客对话", "turns": []},
        )
        client.put(
            "/api/sessions/sess_b",
            headers={**auth_headers, "X-Client-Id": "visitor_b"},
            json={"title": "B 访客对话", "turns": []},
        )
        list_a = client.get("/api/sessions", headers={**auth_headers, "X-Client-Id": "visitor_a"}).json()["sessions"]
        list_b = client.get("/api/sessions", headers={**auth_headers, "X-Client-Id": "visitor_b"}).json()["sessions"]
        self.assertEqual([s["id"] for s in list_a], ["sess_a"])
        self.assertEqual([s["id"] for s in list_b], ["sess_b"])

        # Per-IP rate limiting (RATE_LIMIT_RPM=1)
        with client.stream(
            "POST",
            "/api/chat/stream",
            headers=auth_headers,
            json={"message": "你好", "model": "deepseek-flash"},
        ) as ok_stream:
            self.assertEqual(ok_stream.status_code, 200)
            ok_stream.read()

        limited = client.post(
            "/api/chat/stream",
            headers=auth_headers,
            json={"message": "再问一句", "model": "deepseek-flash"},
        )
        self.assertEqual(limited.status_code, 429)

    def test_hardening_guards_limits_and_concurrency(self):
        # 1. Built-in OpenAPI/Swagger routes disabled
        self.assertEqual(self.client.get("/docs").status_code, 404)
        self.assertEqual(self.client.get("/redoc").status_code, 404)
        self.assertEqual(self.client.get("/openapi.json").status_code, 404)

        # 2. Oversized message rejected cleanly before LLM call
        too_long = self.client.post(
            "/api/chat/stream",
            json={"message": "x" * 2001, "model": "deepseek-flash"},
        )
        self.assertEqual(too_long.status_code, 400)

        # 3. Oversized session payload / turns rejected
        too_many_turns = self.client.put(
            "/api/sessions/sess_turns",
            json={"title": "t", "turns": [{"id": str(i)} for i in range(81)]},
        )
        self.assertEqual(too_many_turns.status_code, 400)

        huge_session = self.client.put(
            "/api/sessions/sess_huge",
            json={"title": "h", "turns": [{"id": "1", "content": "a" * (260 * 1024)}]},
        )
        self.assertEqual(huge_session.status_code, 413)

        # 4. Daily global cap, per-IP chat lock vs global concurrency slot, strict X-Real-IP, read RPM & visitor LRU
        env_path = self.root / "hardened.env"
        env_path.write_text(
            "LLM_BASE_URL=https://api.deepseek.com\n"
            "LLM_API_KEY=secret-test-key\n"
            "RATE_LIMIT_RPM=10\n"
            "GLOBAL_RATE_LIMIT_RPM=10\n"
            "DAILY_LLM_LIMIT=2\n"
            "MAX_CONCURRENT_CHATS=1\n"
            "MAX_CONCURRENT_CHATS_PER_IP=1\n"
            "READ_RATE_LIMIT_RPM=3\n"
            "MAX_VISITOR_DIRS=2\n",
            encoding="utf-8",
        )
        started = threading.Event()
        release = threading.Event()

        def blocking_factory(_spec, catalog, semantic_index, executor):
            def decider(_payload):
                started.set()
                release.wait(timeout=5)
                return {"action": "chat", "message": "ok", "follow_ups": []}

            return DataAgentOrchestrator(
                db_path=self.db,
                catalog=catalog,
                executor=executor,
                main_decider=decider,
                sql_generator=lambda *_a, **_k: {"action": "sql", "sql": "SELECT 1"},
                semantic_index=semantic_index,
            )

        sessions_dir = self.root / "sessions_hardened"
        app = create_app(
            self.db,
            OLIST_CATALOG,
            env_file=env_path,
            cases_path=self.cases_file,
            replay_dir=self.replay_dir,
            static_dir=self.root / "missing_static",
            runs_dir=self.root / "runs_hardened",
            sessions_dir=sessions_dir,
            orchestrator_factory=blocking_factory,
        )
        client = TestClient(app)

        holder_status = []

        def hold_slot():
            with client.stream(
                "POST",
                "/api/chat/stream",
                headers={"X-Real-IP": "1.1.1.1", "X-Forwarded-For": "2.2.2.2"},
                json={"message": "第一个请求", "model": "deepseek-flash"},
            ) as resp:
                holder_status.append(resp.status_code)
                resp.read()

        t = threading.Thread(target=hold_slot)
        t.start()
        self.assertTrue(started.wait(timeout=3))

        # Same IP firing 2nd concurrent chat -> 429 (MAX_CONCURRENT_CHATS_PER_IP=1)
        same_ip_busy = client.post(
            "/api/chat/stream",
            headers={"X-Real-IP": "1.1.1.1"},
            json={"message": "同IP并发占坑", "model": "deepseek-flash"},
        )
        self.assertEqual(same_ip_busy.status_code, 429)

        # Different IP firing while global slot is full -> 503 (MAX_CONCURRENT_CHATS=1, must not burn daily quota)
        busy = client.post(
            "/api/chat/stream",
            headers={"X-Real-IP": "9.9.9.9"},
            json={"message": "并发抢占", "model": "deepseek-flash"},
        )
        self.assertEqual(busy.status_code, 503)

        release.set()
        t.join(timeout=5)
        self.assertEqual(holder_status, [200])

        # Second admitted call succeeds (daily quota 2/2 now used)
        ok2 = client.post(
            "/api/chat/stream",
            headers={"X-Real-IP": "3.3.3.3", "X-Forwarded-For": "4.4.4.4"},
            json={"message": "第二个请求", "model": "deepseek-flash"},
        )
        self.assertEqual(ok2.status_code, 200)

        # Third admitted call hits DAILY_LLM_LIMIT=2 -> 429
        daily_capped = client.post(
            "/api/chat/stream",
            headers={"X-Real-IP": "5.5.5.5", "X-Forwarded-For": "6.6.6.6"},
            json={"message": "超出日限额", "model": "deepseek-flash"},
        )
        self.assertEqual(daily_capped.status_code, 429)

        # Forged X-Forwarded-For without X-Real-IP is completely ignored; X-Real-IP takes precedence
        spoof_env = self.root / "spoof.env"
        spoof_env.write_text(
            "RATE_LIMIT_RPM=1\nMAX_CONCURRENT_CHATS=4\nMAX_CONCURRENT_CHATS_PER_IP=4\nREAD_RATE_LIMIT_RPM=100\n",
            encoding="utf-8",
        )
        spoof_app = create_app(
            self.db,
            OLIST_CATALOG,
            env_file=spoof_env,
            cases_path=self.cases_file,
            replay_dir=self.replay_dir,
            static_dir=self.root / "missing_static",
            runs_dir=self.root / "runs_spoof",
            sessions_dir=self.root / "sessions_spoof",
            orchestrator_factory=blocking_factory,
        )
        release.set()
        spoof_client = TestClient(spoof_app)
        self.assertEqual(
            spoof_client.post(
                "/api/chat/stream",
                headers={"X-Forwarded-For": "8.8.8.1"},
                json={"message": "第一次", "model": "deepseek-flash"},
            ).status_code,
            200,
        )
        self.assertEqual(
            spoof_client.post(
                "/api/chat/stream",
                headers={"X-Forwarded-For": "8.8.8.2"},
                json={"message": "伪造XFF重试", "model": "deepseek-flash"},
            ).status_code,
            429,
        )

        # Read endpoint throttling (READ_RATE_LIMIT_RPM=3 on hardened client)
        for idx in range(3):
            self.assertEqual(
                client.get("/api/sessions", headers={"X-Real-IP": "10.0.0.1"}).status_code,
                200,
                f"read #{idx + 1} should pass",
            )
        self.assertEqual(
            client.get("/api/sessions", headers={"X-Real-IP": "10.0.0.1"}).status_code,
            429,
        )

        # Visitor directory LRU eviction (MAX_VISITOR_DIRS=2)
        for cid in ("vis_1", "vis_2", "vis_3"):
            time.sleep(0.02)
            resp = client.put(
                "/api/sessions/s1",
                headers={"X-Real-IP": "10.0.0.2", "X-Client-Id": cid},
                json={"title": cid, "turns": []},
            )
            self.assertEqual(resp.status_code, 200)
        self.assertFalse((sessions_dir / "vis_1").exists())
        self.assertTrue((sessions_dir / "vis_2").exists())
        self.assertTrue((sessions_dir / "vis_3").exists())
