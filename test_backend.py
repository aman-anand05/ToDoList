"""Unit and integration tests for ToDoList SQLite database and HTTP backend."""

from __future__ import annotations

from http.cookiejar import CookieJar
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from db import AuthenticationError, ConflictError, Database, ValidationError
from server import FileWatcher, LiveReloadHandler, LiveReloadHTTPServer


class ApiClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.cookies = CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.cookies))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ctype else raw
                return resp.status, parsed
        except HTTPError as err:
            raw = err.read().decode("utf-8")
            ctype = err.headers.get("Content-Type", "")
            parsed = json.loads(raw) if "application/json" in ctype else raw
            return err.code, parsed


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.db = Database(self.db_path)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_user_registration_and_auth(self) -> None:
        user = self.db.create_user("Alice_1", "secret123")
        self.assertEqual(user["username"], "Alice_1")

        with self.assertRaises(ConflictError):
            self.db.create_user("alice_1", "anotherpass")

        with self.assertRaises(ValidationError):
            self.db.create_user("ab", "secret123")

        with self.assertRaises(ValidationError):
            self.db.create_user("valid_user", "123")

        authed = self.db.authenticate_user("alice_1", "secret123")
        self.assertEqual(authed["id"], user["id"])

        with self.assertRaises(AuthenticationError):
            self.db.authenticate_user("alice_1", "wrongpass")

    def test_sessions_and_isolated_tasks(self) -> None:
        u1 = self.db.create_user("user_one", "password123")
        u2 = self.db.create_user("user_two", "password123")

        token = self.db.create_session(u1["id"])
        self.assertEqual(self.db.get_user_for_session(token)["id"], u1["id"])

        t1 = self.db.create_task(u1["id"], "Buy milk")
        self.assertFalse(t1["completed"])
        self.assertEqual(len(self.db.list_tasks(u1["id"])), 1)
        self.assertEqual(len(self.db.list_tasks(u2["id"])), 0)

        # User 2 cannot update or delete User 1's task.
        self.assertIsNone(self.db.update_task(u2["id"], t1["id"], completed=True))
        self.assertFalse(self.db.delete_task(u2["id"], t1["id"]))

        updated = self.db.update_task(u1["id"], t1["id"], text="Buy oat milk", completed=True)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["text"], "Buy oat milk")
        self.assertTrue(updated["completed"])

        self.db.delete_session(token)
        self.assertIsNone(self.db.get_user_for_session(token))


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmpdir.name) / "server_test.db")
        self.root = Path(__file__).resolve().parent
        self.watcher = FileWatcher(self.root, interval=1.0)
        self.server = LiveReloadHTTPServer(
            ("127.0.0.1", 0),
            LiveReloadHandler,
            self.root,
            self.watcher,
            self.db,
        )
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.watcher.stop()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def test_auth_and_task_lifecycle(self) -> None:
        alice = ApiClient(self.base_url)
        bob = ApiClient(self.base_url)

        status, body = alice.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

        status, body = alice.request("GET", "/api/auth/me")
        self.assertEqual(status, 200)
        self.assertFalse(body["authenticated"])

        status, _ = alice.request("GET", "/api/tasks")
        self.assertEqual(status, 401)

        # Register Alice
        status, body = alice.request(
            "POST", "/api/auth/register", {"username": "alice", "password": "password123"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(body["user"]["username"], "alice")

        status, body = alice.request("GET", "/api/auth/me")
        self.assertEqual(status, 200)
        self.assertTrue(body["authenticated"])

        # Create task as Alice
        status, body = alice.request("POST", "/api/tasks", {"text": "Write backend tests"})
        self.assertEqual(status, 201)
        task_id = body["task"]["id"]

        # Register Bob and verify isolation
        status, _ = bob.request(
            "POST", "/api/auth/register", {"username": "bob", "password": "password123"}
        )
        self.assertEqual(status, 201)

        status, body = bob.request("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(body["tasks"], [])

        status, _ = bob.request("PATCH", f"/api/tasks/{task_id}", {"completed": True})
        self.assertEqual(status, 404)

        # Update task as Alice
        status, body = alice.request(
            "PATCH", f"/api/tasks/{task_id}", {"text": "Write & pass tests", "completed": True}
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["task"]["completed"])
        self.assertEqual(body["task"]["text"], "Write & pass tests")

        # Logout and login again; tasks remain persisted
        status, _ = alice.request("POST", "/api/auth/logout")
        self.assertEqual(status, 200)

        status, _ = alice.request("GET", "/api/tasks")
        self.assertEqual(status, 401)

        status, _ = alice.request(
            "POST", "/api/auth/login", {"username": "alice", "password": "wrong"}
        )
        self.assertEqual(status, 401)

        status, body = alice.request(
            "POST", "/api/auth/login", {"username": "alice", "password": "password123"}
        )
        self.assertEqual(status, 200)

        status, body = alice.request("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["tasks"]), 1)
        self.assertEqual(body["tasks"][0]["text"], "Write & pass tests")

        # Delete task
        status, _ = alice.request("DELETE", f"/api/tasks/{task_id}")
        self.assertEqual(status, 200)
        status, body = alice.request("GET", "/api/tasks")
        self.assertEqual(body["tasks"], [])

    def test_static_and_protected_paths(self) -> None:
        client = ApiClient(self.base_url)

        status, html = client.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("auth-card", html)
        self.assertIn("/__livereload", html)

        for protected in ["/db.py", "/server.py", "/todolist.db", "/.gitignore"]:
            status, _ = client.request("GET", protected)
            self.assertEqual(status, 404, f"Expected 404 for {protected}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
