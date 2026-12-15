"""Unit and integration tests for ToDoList SQLite database and HTTP backend."""

from __future__ import annotations

from http.cookiejar import CookieJar
import json
from pathlib import Path
import sqlite3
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
        self.assertEqual(user["role"], "user")

        with self.assertRaises(ConflictError):
            self.db.create_user("alice_1", "anotherpass")

        with self.assertRaises(ValidationError):
            self.db.create_user("ab", "secret123")

        with self.assertRaises(ValidationError):
            self.db.create_user("valid_user", "123")

        authed = self.db.authenticate_user("alice_1", "secret123")
        self.assertEqual(authed["id"], user["id"])
        self.assertEqual(authed["role"], "user")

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

    def test_legacy_users_table_migration(self) -> None:
        legacy_path = Path(self.tmpdir.name) / "legacy.db"
        conn = sqlite3.connect(legacy_path)
        conn.execute(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
        conn.close()

        migrated = Database(legacy_path)
        self.assertFalse(migrated.has_admin())
        user = migrated.create_user("legacy_user", "secret123")
        self.assertEqual(user["role"], "user")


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
        self.assertEqual(body["user"]["role"], "user")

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

    def test_contact_and_admin_dashboard_flow(self) -> None:
        visitor = ApiClient(self.base_url)
        user_client = ApiClient(self.base_url)
        admin_client = ApiClient(self.base_url)

        # Before admin setup
        status, body = admin_client.request("GET", "/api/admin/status")
        self.assertEqual(status, 200)
        self.assertFalse(body["has_admin"])
        self.assertFalse(body["is_admin"])

        # Visitor submits contact form
        status, body = visitor.request(
            "POST",
            "/api/contact",
            {
                "name": "Guest Visitor",
                "email": "guest@example.com",
                "subject": "Question",
                "message": "How do I sync tasks across devices?",
            },
        )
        self.assertEqual(status, 201)
        visitor_msg_id = body["contact"]["id"]
        self.assertEqual(body["contact"]["status"], "new")

        # Invalid contact email fails validation
        status, _ = visitor.request(
            "POST",
            "/api/contact",
            {
                "name": "Guest",
                "email": "bad-email",
                "subject": "Hi",
                "message": "Hello there!",
            },
        )
        self.assertEqual(status, 400)

        # Registered user submits contact message and creates a task
        status, reg_body = user_client.request(
            "POST", "/api/auth/register", {"username": "charlie", "password": "password123"}
        )
        self.assertEqual(status, 201)
        charlie_id = reg_body["user"]["id"]

        status, task_body = user_client.request("POST", "/api/tasks", {"text": "User task"})
        self.assertEqual(status, 201)
        charlie_task_id = task_body["task"]["id"]

        status, _ = user_client.request(
            "POST",
            "/api/contact",
            {
                "name": "Charlie",
                "email": "charlie@example.com",
                "subject": "Feature request",
                "message": "Please add dark mode support.",
            },
        )
        self.assertEqual(status, 201)

        # Regular user cannot access admin overview
        status, _ = user_client.request("GET", "/api/admin/overview")
        self.assertEqual(status, 403)

        # Initialize primary admin account
        status, admin_body = admin_client.request(
            "POST", "/api/admin/setup", {"username": "superadmin", "password": "adminpassword"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(admin_body["user"]["role"], "admin")
        admin_id = admin_body["user"]["id"]

        # Second admin setup must fail
        status, _ = user_client.request(
            "POST", "/api/admin/setup", {"username": "rogueadmin", "password": "adminpassword"}
        )
        self.assertEqual(status, 409)

        # Admin fetches overview
        status, overview = admin_client.request("GET", "/api/admin/overview")
        self.assertEqual(status, 200)
        self.assertEqual(overview["stats"]["total_users"], 2)
        self.assertEqual(overview["stats"]["total_admins"], 1)
        self.assertEqual(overview["stats"]["total_tasks"], 1)
        self.assertEqual(overview["stats"]["total_messages"], 2)
        self.assertEqual(overview["stats"]["new_messages"], 2)

        # Admin updates contact message status and note
        status, updated_msg = admin_client.request(
            "PATCH",
            f"/api/admin/messages/{visitor_msg_id}",
            {"status": "resolved", "admin_note": "Create an account to sync across devices."},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated_msg["message"]["status"], "resolved")

        # User sees their own contact messages
        status, mine = user_client.request("GET", "/api/contact/mine")
        self.assertEqual(status, 200)
        self.assertEqual(len(mine["messages"]), 1)
        self.assertEqual(mine["messages"][0]["subject"], "Feature request")

        # Admin cannot demote or delete self
        status, _ = admin_client.request(
            "PATCH", f"/api/admin/users/{admin_id}", {"role": "user"}
        )
        self.assertEqual(status, 409)
        status, _ = admin_client.request("DELETE", f"/api/admin/users/{admin_id}")
        self.assertEqual(status, 409)

        # Admin promotes then demotes Charlie, moderates task, deletes visitor message
        status, promoted = admin_client.request(
            "PATCH", f"/api/admin/users/{charlie_id}", {"role": "admin"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(promoted["user"]["role"], "admin")

        status, demoted = admin_client.request(
            "PATCH", f"/api/admin/users/{charlie_id}", {"role": "user"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(demoted["user"]["role"], "user")

        status, _ = admin_client.request("DELETE", f"/api/admin/tasks/{charlie_task_id}")
        self.assertEqual(status, 200)

        status, _ = admin_client.request("DELETE", f"/api/admin/messages/{visitor_msg_id}")
        self.assertEqual(status, 200)

        status, _ = admin_client.request("DELETE", f"/api/admin/users/{charlie_id}")
        self.assertEqual(status, 200)

    def test_static_and_protected_paths(self) -> None:
        client = ApiClient(self.base_url)

        for page, marker in [
            ("/", "auth-card"),
            ("/contact.html", "contact-form"),
            ("/admin.html", "admin-dashboard"),
        ]:
            status, html = client.request("GET", page)
            self.assertEqual(status, 200, f"Expected 200 for {page}")
            self.assertIn(marker, html)
            self.assertIn("/__livereload", html)

        for protected in ["/db.py", "/server.py", "/todolist.db", "/.gitignore"]:
            status, _ = client.request("GET", protected)
            self.assertEqual(status, 404, f"Expected 404 for {protected}")

    def test_pwa_assets_and_headers(self) -> None:
        for asset in ["/sw.js", "/manifest.webmanifest", "/shared.js"]:
            req = Request(f"{self.base_url}{asset}", method="GET")
            with build_opener().open(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200, f"Expected 200 for {asset}")
                self.assertEqual(
                    resp.headers.get("Cache-Control"),
                    "no-store, must-revalidate",
                )
                body = resp.read().decode("utf-8")
                if asset == "/manifest.webmanifest":
                    manifest = json.loads(body)
                    self.assertEqual(manifest.get("id"), "./")
                    self.assertGreaterEqual(len(manifest.get("shortcuts", [])), 3)
                elif asset == "/sw.js":
                    self.assertIn("SKIP_WAITING", body)
                    self.assertIn("todolist-v5", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
