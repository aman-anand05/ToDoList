#!/usr/bin/env python3
"""Local Python server with SQLite backend API, user auth, contact, admin, and SSE live-reload."""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import threading
from urllib.parse import parse_qs, unquote, urlsplit

from db import (
    SESSION_TTL_DAYS,
    AuthenticationError,
    ConflictError,
    Database,
    ValidationError,
)

WATCHED_EXTENSIONS = {".html", ".css", ".js", ".webmanifest", ".svg", ".png"}
PROTECTED_EXTENSIONS = {".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".py", ".pyc"}
SESSION_COOKIE_NAME = "todolist_session"
SESSION_MAX_AGE_SECONDS = SESSION_TTL_DAYS * 24 * 60 * 60
MAX_JSON_BODY_BYTES = 64 * 1024

LIVERELOAD_ENDPOINT = "/__livereload"
LIVERELOAD_SNIPPET = """
<script>
(() => {
  if (!("EventSource" in window)) return;
  let reloadTimer = null;
  const source = new EventSource("/__livereload");
  source.addEventListener("reload", () => {
    clearTimeout(reloadTimer);
    reloadTimer = setTimeout(() => window.location.reload(), 60);
  });
})();
</script>
""".strip()


class FileWatcher:
    """Polls project files for changes and notifies connected SSE clients."""

    def __init__(self, root: Path, interval: float = 0.35) -> None:
        self.root = root
        self.interval = interval
        self.version = 0
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._snapshot = self._scan()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._condition:
            self._condition.notify_all()

    def wait_for_change(self, last_version: int, timeout: float = 15.0) -> tuple[int, bool]:
        """Wait until version advances or timeout expires."""
        with self._condition:
            if self.version == last_version and not self._stop_event.is_set():
                self._condition.wait(timeout=timeout)
            return self.version, self.version != last_version

    def _scan(self) -> dict[str, int]:
        state: dict[str, int] = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "__pycache__"]
            for name in filenames:
                if name.startswith("."):
                    continue
                path = Path(dirpath) / name
                if path.suffix.lower() not in WATCHED_EXTENSIONS:
                    continue
                try:
                    state[str(path)] = path.stat().st_mtime_ns
                except OSError:
                    continue
        return state

    def _run(self) -> None:
        while not self._stop_event.wait(self.interval):
            current = self._scan()
            if current != self._snapshot:
                self._snapshot = current
                with self._condition:
                    self.version += 1
                    self._condition.notify_all()


class LiveReloadHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls,
        root: Path,
        watcher: FileWatcher,
        db: Database,
    ):
        self.root = root
        self.watcher = watcher
        self.db = db
        super().__init__(server_address, handler_cls)


class LiveReloadHandler(SimpleHTTPRequestHandler):
    """Serves static files, SSE live-reload, and JSON API routes."""

    protocol_version = "HTTP/1.1"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, directory=str(self.server_root(*args)), **kwargs)

    @staticmethod
    def server_root(*args) -> Path:
        server = args[2] if len(args) > 2 else None
        return server.root if server else Path.cwd()

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    @staticmethod
    def _is_protected_path(url_path: str) -> bool:
        parts = [p for p in unquote(url_path).split("/") if p]
        if any(p.startswith(".") or p == "__pycache__" for p in parts):
            return True
        if not parts:
            return False
        name = parts[-1].lower()
        return any(name.endswith(ext) for ext in PROTECTED_EXTENSIONS)

    def _get_session_token(self) -> str | None:
        raw_cookie = self.headers.get("Cookie")
        if not raw_cookie:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw_cookie)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def _current_user(self) -> dict | None:
        return self.server.db.get_user_for_session(self._get_session_token())

    def _session_cookie_header(self, token: str, max_age: int) -> str:
        return (
            f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        )

    def _read_json_body(self) -> dict:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return {}
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValidationError("Invalid Content-Length header.") from exc
        if length < 0:
            raise ValidationError("Invalid Content-Length header.")
        if length > MAX_JSON_BODY_BYTES:
            raise OverflowError("Request body too large.")
        if length == 0:
            return {}

        raw_bytes = self.rfile.read(length)
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("Request body must be valid JSON.") from exc
        if not isinstance(data, dict):
            raise ValidationError("JSON body must be an object.")
        return data

    def _send_json(
        self,
        status: HTTPStatus,
        payload: dict,
        *,
        headers: list[tuple[str, str]] | None = None,
        send_body: bool = True,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if headers:
            for key, value in headers:
                self.send_header(key, value)
        self.end_headers()
        if send_body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _require_auth(self) -> dict | None:
        user = self._current_user()
        if user is None:
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Authentication required."})
            return None
        return user

    def _require_admin(self) -> dict | None:
        user = self._require_auth()
        if user is None:
            return None
        if user.get("role") != "admin":
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Admin privileges required."})
            return None
        return user

    @staticmethod
    def _single_segment_after(parsed_path: str, prefix: str) -> str | None:
        if not parsed_path.startswith(prefix):
            return None
        remainder = parsed_path[len(prefix) :]
        if not remainder or "/" in remainder:
            return None
        return unquote(remainder)

    @staticmethod
    def _parse_int_id(raw_id: str, label: str = "ID") -> int:
        try:
            val = int(raw_id)
        except ValueError as exc:
            raise ValidationError(f"Invalid {label}.") from exc
        if val <= 0:
            raise ValidationError(f"Invalid {label}.")
        return val

    def _handle_api(self, method: str) -> None:
        split = urlsplit(self.path)
        parsed_path = split.path
        query = parse_qs(split.query)
        db: Database = self.server.db

        try:
            if parsed_path == "/api/health" and method == "GET":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if parsed_path == "/api/auth/me" and method == "GET":
                user = self._current_user()
                self._send_json(
                    HTTPStatus.OK,
                    {"authenticated": user is not None, "user": user},
                )
                return

            if parsed_path == "/api/auth/register" and method == "POST":
                body = self._read_json_body()
                user = db.create_user(body.get("username"), body.get("password"))
                token = db.create_session(user["id"])
                self._send_json(
                    HTTPStatus.CREATED,
                    {"user": user},
                    headers=[("Set-Cookie", self._session_cookie_header(token, SESSION_MAX_AGE_SECONDS))],
                )
                return

            if parsed_path == "/api/auth/login" and method == "POST":
                body = self._read_json_body()
                user = db.authenticate_user(body.get("username"), body.get("password"))
                token = db.create_session(user["id"])
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    headers=[("Set-Cookie", self._session_cookie_header(token, SESSION_MAX_AGE_SECONDS))],
                )
                return

            if parsed_path == "/api/auth/logout" and method == "POST":
                db.delete_session(self._get_session_token())
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    headers=[("Set-Cookie", self._session_cookie_header("", 0))],
                )
                return

            if parsed_path == "/api/contact" and method == "POST":
                body = self._read_json_body()
                user = self._current_user()
                contact = db.create_contact_message(
                    user_id=user["id"] if user else None,
                    name=body.get("name"),
                    email=body.get("email"),
                    subject=body.get("subject"),
                    message=body.get("message"),
                )
                self._send_json(HTTPStatus.CREATED, {"contact": contact})
                return

            if parsed_path == "/api/contact/mine" and method == "GET":
                user = self._require_auth()
                if user is None:
                    return
                messages = db.list_contact_messages_for_user(user["id"])
                self._send_json(HTTPStatus.OK, {"messages": messages})
                return

            if parsed_path == "/api/tasks":
                user = self._require_auth()
                if user is None:
                    return
                if method == "GET":
                    tasks = db.list_tasks(user["id"])
                    self._send_json(HTTPStatus.OK, {"tasks": tasks})
                    return
                if method == "POST":
                    body = self._read_json_body()
                    completed = body.get("completed", False)
                    task = db.create_task(user["id"], body.get("text"), completed=completed)
                    self._send_json(HTTPStatus.CREATED, {"task": task})
                    return
                if method == "DELETE":
                    deleted = db.clear_tasks(user["id"])
                    self._send_json(HTTPStatus.OK, {"deleted": deleted})
                    return

            task_id = self._single_segment_after(parsed_path, "/api/tasks/")
            if task_id is not None:
                user = self._require_auth()
                if user is None:
                    return
                if method in {"PATCH", "PUT"}:
                    body = self._read_json_body()
                    has_text = "text" in body
                    has_completed = "completed" in body
                    updated = db.update_task(
                        user["id"],
                        task_id,
                        text=body["text"] if has_text else None,
                        completed=body["completed"] if has_completed else None,
                    )
                    if updated is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Task not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"task": updated})
                    return
                if method == "DELETE":
                    removed = db.delete_task(user["id"], task_id)
                    if not removed:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Task not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

            # Admin status & one-time bootstrap
            if parsed_path == "/api/admin/status" and method == "GET":
                user = self._current_user()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "has_admin": db.has_admin(),
                        "is_admin": bool(user and user.get("role") == "admin"),
                        "user": user,
                    },
                )
                return

            if parsed_path == "/api/admin/setup" and method == "POST":
                body = self._read_json_body()
                admin_user = db.create_initial_admin(body.get("username"), body.get("password"))
                token = db.create_session(admin_user["id"])
                self._send_json(
                    HTTPStatus.CREATED,
                    {"user": admin_user},
                    headers=[("Set-Cookie", self._session_cookie_header(token, SESSION_MAX_AGE_SECONDS))],
                )
                return

            if parsed_path == "/api/admin/overview" and method == "GET":
                admin = self._require_admin()
                if admin is None:
                    return
                status_filter = query.get("message_status", ["all"])[0]
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "stats": db.get_admin_stats(),
                        "users": db.list_users_admin(),
                        "messages": db.list_all_contact_messages(status_filter),
                        "tasks": db.list_all_tasks_admin(),
                    },
                )
                return

            admin_user_id_raw = self._single_segment_after(parsed_path, "/api/admin/users/")
            if admin_user_id_raw is not None:
                admin = self._require_admin()
                if admin is None:
                    return
                target_user_id = self._parse_int_id(admin_user_id_raw, "user ID")
                if method in {"PATCH", "PUT"}:
                    body = self._read_json_body()
                    updated_user = db.update_user_role(
                        target_user_id, body.get("role"), admin["id"]
                    )
                    if updated_user is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "User not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"user": updated_user})
                    return
                if method == "DELETE":
                    removed = db.delete_user_admin(target_user_id, admin["id"])
                    if not removed:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "User not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

            admin_msg_id_raw = self._single_segment_after(parsed_path, "/api/admin/messages/")
            if admin_msg_id_raw is not None:
                admin = self._require_admin()
                if admin is None:
                    return
                message_id = self._parse_int_id(admin_msg_id_raw, "message ID")
                if method in {"PATCH", "PUT"}:
                    body = self._read_json_body()
                    updated_msg = db.update_contact_message(
                        message_id,
                        status=body["status"] if "status" in body else None,
                        admin_note=body["admin_note"] if "admin_note" in body else None,
                    )
                    if updated_msg is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Message not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"message": updated_msg})
                    return
                if method == "DELETE":
                    removed = db.delete_contact_message(message_id)
                    if not removed:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Message not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

            admin_task_id = self._single_segment_after(parsed_path, "/api/admin/tasks/")
            if admin_task_id is not None:
                admin = self._require_admin()
                if admin is None:
                    return
                if method == "DELETE":
                    removed = db.delete_task_admin(admin_task_id)
                    if not removed:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Task not found."})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "API endpoint not found."})
        except ValidationError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except ConflictError as exc:
            self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except AuthenticationError as exc:
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
        except OverflowError as exc:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": str(exc)})
        except Exception:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal server error."})

    def do_GET(self) -> None:
        parsed_path = urlsplit(self.path).path
        if parsed_path == LIVERELOAD_ENDPOINT:
            self._handle_livereload()
            return
        if parsed_path.startswith("/api/"):
            self._handle_api("GET")
            return
        if self._is_protected_path(parsed_path):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        if self._try_serve_html(parsed_path, send_body=True):
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        parsed_path = urlsplit(self.path).path
        if parsed_path.startswith("/api/"):
            self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."}, send_body=False)
            return
        if self._is_protected_path(parsed_path):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        if self._try_serve_html(parsed_path, send_body=False):
            return
        super().do_HEAD()

    def do_POST(self) -> None:
        parsed_path = urlsplit(self.path).path
        if parsed_path.startswith("/api/"):
            self._handle_api("POST")
            return
        self.send_error(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed")

    def do_PATCH(self) -> None:
        parsed_path = urlsplit(self.path).path
        if parsed_path.startswith("/api/"):
            self._handle_api("PATCH")
            return
        self.send_error(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed")

    def do_PUT(self) -> None:
        parsed_path = urlsplit(self.path).path
        if parsed_path.startswith("/api/"):
            self._handle_api("PUT")
            return
        self.send_error(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed")

    def do_DELETE(self) -> None:
        parsed_path = urlsplit(self.path).path
        if parsed_path.startswith("/api/"):
            self._handle_api("DELETE")
            return
        self.send_error(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed")

    def _resolve_html_path(self, url_path: str) -> Path | None:
        rel = unquote(url_path).lstrip("/")
        target = (self.server.root / rel).resolve()
        root_resolved = self.server.root.resolve()
        if target != root_resolved and root_resolved not in target.parents:
            return None
        if target.is_dir():
            target = target / "index.html"
        if target.is_file() and target.suffix.lower() in {".html", ".htm"}:
            return target
        return None

    def _try_serve_html(self, url_path: str, send_body: bool) -> bool:
        html_path = self._resolve_html_path(url_path)
        if html_path is None:
            return False

        try:
            content = html_path.read_text(encoding="utf-8")
        except OSError:
            return False

        if "</body>" in content:
            content = content.replace("</body>", f"{LIVERELOAD_SNIPPET}\n</body>", 1)
        else:
            content = f"{content}\n{LIVERELOAD_SNIPPET}\n"

        payload = content.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if send_body:
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
        return True

    def _handle_livereload(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        version = self.server.watcher.version
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                next_version, changed = self.server.watcher.wait_for_change(version, timeout=15.0)
                if changed:
                    version = next_version
                    self.wfile.write(f"event: reload\ndata: {version}\n\n".encode("utf-8"))
                else:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def log_message(self, format: str, *args) -> None:
        # Keep console logs clean and skip SSE keepalive noise.
        if args and isinstance(args[0], str) and LIVERELOAD_ENDPOINT in args[0]:
            return
        super().log_message(format, *args)


def get_lan_ip() -> str | None:
    """Best-effort detection of the machine's LAN IPv4 address for mobile testing."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        return ip if ip and not ip.startswith("127.") else None
    except OSError:
        return None
    finally:
        sock.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ToDoList backend and live-reload server.")
    parser.add_argument("--host", default="0.0.0.0", help="Host/IP to bind (default: 0.0.0.0)")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="Port to listen on (default: 8000)",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Optional path to SQLite database file (default: ./todolist.db)",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    db = Database(args.db)

    env_admin_user = os.environ.get("TODOLIST_ADMIN_USERNAME")
    env_admin_pass = os.environ.get("TODOLIST_ADMIN_PASSWORD")
    if env_admin_user and env_admin_pass:
        db.ensure_admin_user(env_admin_user, env_admin_pass)

    watcher = FileWatcher(root)
    watcher.start()

    server = LiveReloadHTTPServer((args.host, args.port), LiveReloadHandler, root, watcher, db)
    lan_ip = get_lan_ip()

    print(f"Serving {root}")
    print(f"Database: {db.db_path}")
    print(f"Local:   http://localhost:{args.port}")
    if lan_ip:
        print(f"Mobile:  http://{lan_ip}:{args.port}")
    print("Live reload active on /__livereload (Ctrl+C to stop)")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        watcher.stop()
        server.server_close()


if __name__ == "__main__":
    main()
