import json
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
