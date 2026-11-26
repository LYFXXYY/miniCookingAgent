#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""鉴权契约测试 — 验证令牌签发/校验、端点门禁与会话归属隔离。

用法：
    PYTHONIOENCODING=utf-8 .venv/bin/python -m pytest test/test_auth_contract.py -v

全部用临时库与假令牌，不需要模型端点、KG 数据或已构建索引。
"""

import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 运行库路径在 setUp 里逐用例 patch，避免影响同样依赖 _db_path 的其他测试模块
import backend.chat_persistence as chat_persistence
import backend.memory_store as memory_store

os.environ.setdefault("AUTH_SECRET", "test-secret-value")
os.environ["AUTH_MAX_USERS"] = "10"
os.environ["AUTH_LOGIN_MAX_FAILURES"] = "3"

from fastapi.testclient import TestClient

from backend import auth_service
from backend.app import app
from backend.memory_store import create_session

try:  # 握手被拒绝时 TestClient 抛出的类型在不同版本里名字不同
    from starlette.testclient import WebSocketDisconnect
except ImportError:  # pragma: no cover
    WebSocketDisconnect = RuntimeError


def _purge_db(path: str) -> None:
    """删掉测试库及其 WAL 侧文件，避免上一个用例的数据复活。"""
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink(missing_ok=True)


class AuthContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        # 逐用例打补丁并在 tearDown 还原：模块级替换会污染同样 patch _db_path 的其他测试
        self._db_file = tempfile.mktemp(suffix=".sqlite3")
        self._db_patch = mock.patch.object(
            chat_persistence, "_db_path", lambda: Path(self._db_file)
        )
        self._db_patch.start()
        auth_service.reset_login_throttle()
        memory_store.clear_sessions()
        chat_persistence.init_db()
        auth_service.init_auth_store()

    def tearDown(self):
        self._db_patch.stop()
        _purge_db(self._db_file)

    # ── helpers ──

    def _register(self, username="tester", password="Passw0rd!"):
        response = self.client.post(
            "/auth/register", json={"username": username, "password": password, "role": "user"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["access_token"]

    def _auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    # ── 注册与登录 ──

    def test_register_then_login_returns_verifiable_token(self):
        self._register()
        response = self.client.post(
            "/auth/login", json={"username": "tester", "password": "Passw0rd!"}
        )
        self.assertEqual(response.status_code, 200)
        payload = auth_service.decode_token(response.json()["access_token"])
        self.assertEqual(payload["username"], "tester")
        self.assertEqual(payload["role"], "user")

    def test_wrong_password_is_rejected(self):
        self._register()
        response = self.client.post(
            "/auth/login", json={"username": "tester", "password": "WrongPass1"}
        )
        self.assertEqual(response.status_code, 401)

    def test_duplicate_username_is_conflict(self):
        self._register()
        response = self.client.post(
            "/auth/register", json={"username": "tester", "password": "AnotherPass1"}
        )
        self.assertEqual(response.status_code, 409)

    def test_short_password_is_rejected(self):
        response = self.client.post(
            "/auth/register", json={"username": "shorty", "password": "abc"}
        )
        self.assertEqual(response.status_code, 422)

    def test_admin_role_requires_valid_code(self):
        response = self.client.post(
            "/auth/register",
            json={"username": "boss", "password": "Passw0rd!", "role": "admin"},
        )
        self.assertEqual(response.status_code, 403)

    def test_password_is_stored_hashed(self):
        self._register(password="Passw0rd!")
        with sqlite3.connect(self._db_file) as conn:
            stored = conn.execute(
                "SELECT password_hash FROM app_users WHERE username = 'tester'"
            ).fetchone()[0]
        self.assertTrue(stored.startswith("pbkdf2_sha256$"))
        self.assertNotIn("Passw0rd!", stored)

    def test_login_throttles_repeated_failures(self):
        self._register()
        for _ in range(3):
            self.client.post(
                "/auth/login",
                json={"username": "tester", "password": "WrongPass1"},
                headers={"host": "testserver"},
            )
        response = self.client.post(
            "/auth/login", json={"username": "tester", "password": "Passw0rd!"}
        )
        self.assertEqual(response.status_code, 429)

    # ── 令牌完整性与过期 ──

    def test_tampered_token_is_rejected(self):
        token = self._register()
        body, _, signature = token.partition(".")
        with self.assertRaises(auth_service.AuthError):
            auth_service.decode_token(f"{body}.{signature[:-2]}xx")

    def test_expired_token_is_rejected(self):
        token = self._register()
        with mock.patch("backend.auth_service.time.time", return_value=time.time() + 10**6):
            with self.assertRaises(auth_service.AuthError):
                auth_service.decode_token(token)

    # ── 端点门禁 ──

    def test_business_endpoints_require_token(self):
        for path in ("/sessions", "/comparisons"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        self.assertEqual(
            self.client.post(
                "/chat/stream",
                json={"message": "宫保鸡丁怎么做", "session_id": "s_anon"},
            ).status_code,
            401,
        )
        self.assertEqual(self.client.get("/auth/me").status_code, 401)

    def test_readiness_endpoints_stay_open(self):
        # deploy.sh / start_docker.sh 无令牌轮询这两个端点
        self.assertEqual(self.client.get("/health/model").status_code, 200)
        self.assertEqual(self.client.get("/retrieval/status").status_code, 200)

    def test_export_requires_token(self):
        response = self.client.post("/comparisons/export", json={})
        self.assertEqual(response.status_code, 401)

    # ── 会话归属隔离 ──

    def test_sessions_are_scoped_to_owner(self):
        token_a = self._register("alice", "Passw0rd!")
        token_b = self._register("bob", "Passw0rd!")
        create_session("sess_a", retrieval_backend="kg", owner="alice")
        create_session("sess_b", retrieval_backend="kg", owner="bob")

        listing = self.client.get("/sessions", headers=self._auth(token_a)).json()["sessions"]
        self.assertEqual([item["session_id"] for item in listing], ["sess_a"])

        # 读别人的会话与读不存在的会话返回同一状态，不泄露存在性
        self.assertEqual(
            self.client.get("/sessions/sess_b", headers=self._auth(token_a)).status_code, 404
        )
        self.assertEqual(
            self.client.get("/sessions/sess_b", headers=self._auth(token_b)).status_code, 200
        )

    def test_delete_other_users_session_is_not_allowed(self):
        token_b = self._register("bob2", "Passw0rd!")
        self._register("alice2", "Passw0rd!")
        create_session("sess_owned_by_alice", retrieval_backend="kg", owner="alice2")
        response = self.client.delete(
            "/sessions/sess_owned_by_alice", headers=self._auth(token_b)
        )
        self.assertEqual(response.status_code, 404)

    def test_legacy_unowned_session_is_not_listed(self):
        token = self._register("carol", "Passw0rd!")
        create_session("sess_legacy", retrieval_backend="kg")  # 无归属的历史会话
        listing = self.client.get("/sessions", headers=self._auth(token)).json()["sessions"]
        self.assertEqual(listing, [])

    # ── 语音通道 ──

    def test_asr_socket_rejects_invalid_token(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/asr/ws?client_id=browser_x&token=garbage"):
                pass

    def test_asr_socket_rejects_missing_token(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/asr/ws?client_id=browser_y"):
                pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
