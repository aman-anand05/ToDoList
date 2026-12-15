"""SQLite database and authentication/task/contact/admin persistence for ToDoList."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "todolist.db"
SESSION_TTL_DAYS = 30
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
MIN_PASSWORD_LEN = 6
MAX_PASSWORD_LEN = 128
MAX_TASK_LEN = 500
MAX_CONTACT_NAME_LEN = 80
MAX_CONTACT_EMAIL_LEN = 120
MAX_CONTACT_SUBJECT_LEN = 120
MAX_CONTACT_MESSAGE_LEN = 2000
MAX_ADMIN_NOTE_LEN = 1000
VALID_ROLES = {"user", "admin"}
VALID_CONTACT_STATUSES = {"new", "in_progress", "resolved"}
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


class ValidationError(ValueError):
    """Raised when user input fails validation."""


class ConflictError(ValueError):
    """Raised when creating a duplicate resource or conflicting state."""


class AuthenticationError(ValueError):
    """Raised when login credentials are invalid."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def hash_password(password: str) -> str:
    """Hash a plaintext password using scrypt with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        scheme, n_str, r_str, p_str, salt_hex, digest_hex = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_str),
            r=int(r_str),
            p=int(p_str),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_username(username: object) -> str:
    if not isinstance(username, str):
        raise ValidationError("Username must be a string.")
    cleaned = username.strip()
    if not USERNAME_RE.fullmatch(cleaned):
        raise ValidationError(
            "Username must be 3-32 characters and use only letters, numbers, ., _, or -."
        )
    return cleaned


def validate_password(password: object) -> str:
    if not isinstance(password, str):
        raise ValidationError("Password must be a string.")
    if len(password) < MIN_PASSWORD_LEN:
        raise ValidationError(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
    if len(password) > MAX_PASSWORD_LEN:
        raise ValidationError(f"Password must be at most {MAX_PASSWORD_LEN} characters.")
    return password


def validate_task_text(text: object) -> str:
    if not isinstance(text, str):
        raise ValidationError("Task text must be a string.")
    cleaned = text.strip()
    if not cleaned:
        raise ValidationError("Task text cannot be empty.")
    if len(cleaned) > MAX_TASK_LEN:
        raise ValidationError(f"Task text must be at most {MAX_TASK_LEN} characters.")
    return cleaned


def validate_bounded_text(value: object, field_name: str, min_len: int, max_len: int) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if len(cleaned) < min_len:
        raise ValidationError(f"{field_name} must be at least {min_len} characters.")
    if len(cleaned) > max_len:
        raise ValidationError(f"{field_name} must be at most {max_len} characters.")
    return cleaned


def validate_email(email: object) -> str:
    cleaned = validate_bounded_text(email, "Email", 3, MAX_CONTACT_EMAIL_LEN)
    if not EMAIL_RE.fullmatch(cleaned):
        raise ValidationError("Please enter a valid email address.")
    return cleaned


class Database:
    """Thread-safe SQLite repository for users, sessions, tasks, and contact messages."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_path = os.environ.get("TODOLIST_DB")
        resolved = (
            Path(db_path)
            if db_path is not None
            else Path(env_path)
            if env_path
            else DEFAULT_DB_PATH
        )
        self.db_path = resolved
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0,
                    position INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS contact_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NULL,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    message TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'new',
                    admin_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_user_pos
                    ON tasks(user_id, position, created_at);
                CREATE INDEX IF NOT EXISTS idx_sessions_user
                    ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_expires
                    ON sessions(expires_at);
                CREATE INDEX IF NOT EXISTS idx_contact_status_created
                    ON contact_messages(status, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_contact_user_created
                    ON contact_messages(user_id, created_at DESC);
                """
            )

            # Migrate existing users table if created before the role column existed.
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "role" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user';")

    def has_admin(self) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM users WHERE role = 'admin' LIMIT 1"
            ).fetchone()
            return row is not None

    def _insert_user(self, username: object, password: object, role: str) -> dict:
        if role not in VALID_ROLES:
            raise ValidationError("Invalid user role.")
        clean_username = validate_username(username)
        clean_password = validate_password(password)
        pw_hash = hash_password(clean_password)
        now = iso_utc(utc_now())

        with self._connect() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                    (clean_username, pw_hash, role, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("That username is already taken.") from exc

            return {
                "id": cursor.lastrowid,
                "username": clean_username,
                "role": role,
                "created_at": now,
            }

    def create_user(self, username: object, password: object) -> dict:
        return self._insert_user(username, password, "user")

    def create_initial_admin(self, username: object, password: object) -> dict:
        clean_username = validate_username(username)
        clean_password = validate_password(password)
        pw_hash = hash_password(clean_password)
        now = iso_utc(utc_now())

        with self._connect() as conn:
            existing_admin = conn.execute(
                "SELECT 1 FROM users WHERE role = 'admin' LIMIT 1"
            ).fetchone()
            if existing_admin is not None:
                raise ConflictError("An admin account is already initialized.")
            try:
                cursor = conn.execute(
                    "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, 'admin', ?)",
                    (clean_username, pw_hash, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("That username is already taken.") from exc

            return {
                "id": cursor.lastrowid,
                "username": clean_username,
                "role": "admin",
                "created_at": now,
            }

    def ensure_admin_user(self, username: str, password: str) -> dict:
        """Ensure an admin user exists (used when configured via env vars)."""
        clean_username = validate_username(username)
        clean_password = validate_password(password)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, role, created_at FROM users WHERE username = ?",
                (clean_username,),
            ).fetchone()
            if row is not None:
                if row["role"] != "admin":
                    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (row["id"],))
                return {
                    "id": row["id"],
                    "username": row["username"],
                    "role": "admin",
                    "created_at": row["created_at"],
                }
        return self._insert_user(clean_username, clean_password, "admin")

    def authenticate_user(self, username: object, password: object) -> dict:
        if not isinstance(username, str) or not isinstance(password, str):
            raise AuthenticationError("Invalid username or password.")
        clean_username = username.strip()
        if not clean_username or not password:
            raise AuthenticationError("Invalid username or password.")

        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, role, created_at FROM users WHERE username = ?",
                (clean_username,),
            ).fetchone()

        if row is None or not verify_password(password, row["password_hash"]):
            raise AuthenticationError("Invalid username or password.")

        return {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
            "created_at": row["created_at"],
        }

    def create_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(token)
        now = utc_now()
        expires = now + timedelta(days=SESSION_TTL_DAYS)

        with self._connect() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE expires_at <= ?",
                (iso_utc(now),),
            )
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, iso_utc(now), iso_utc(expires)),
            )
        return token

    def get_user_for_session(self, token: str | None) -> dict | None:
        if not token:
            return None
        token_hash = hash_session_token(token)
        now_iso = iso_utc(utc_now())

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.id, u.username, u.role, u.created_at, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()

            if row is None:
                return None

            if row["expires_at"] <= now_iso:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                return None

            return {
                "id": row["id"],
                "username": row["username"],
                "role": row["role"],
                "created_at": row["created_at"],
            }

    def delete_session(self, token: str | None) -> None:
        if not token:
            return
        token_hash = hash_session_token(token)
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "text": row["text"],
            "completed": bool(row["completed"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_tasks(self, user_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, text, completed, created_at, updated_at
                FROM tasks
                WHERE user_id = ?
                ORDER BY position ASC, created_at ASC
                """,
                (user_id,),
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def create_task(self, user_id: int, text: object, completed: object = False) -> dict:
        clean_text = validate_task_text(text)
        if not isinstance(completed, bool):
            raise ValidationError("Completed flag must be a boolean.")

        task_id = secrets.token_hex(8)
        now = iso_utc(utc_now())

        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 AS next_pos FROM tasks WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            next_pos = int(row["next_pos"]) if row is not None else 0
            conn.execute(
                """
                INSERT INTO tasks (id, user_id, text, completed, position, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (task_id, user_id, clean_text, int(completed), next_pos, now, now),
            )

        return {
            "id": task_id,
            "text": clean_text,
            "completed": completed,
            "created_at": now,
            "updated_at": now,
        }

    def update_task(
        self,
        user_id: int,
        task_id: str,
        *,
        text: object = None,
        completed: object = None,
    ) -> dict | None:
        updates: list[str] = []
        params: list[object] = []

        if text is not None:
            updates.append("text = ?")
            params.append(validate_task_text(text))

        if completed is not None:
            if not isinstance(completed, bool):
                raise ValidationError("Completed flag must be a boolean.")
            updates.append("completed = ?")
            params.append(int(completed))

        if not updates:
            raise ValidationError("No fields provided to update.")

        now = iso_utc(utc_now())
        updates.append("updated_at = ?")
        params.append(now)
        params.extend([task_id, user_id])

        with self._connect() as conn:
            cursor = conn.execute(
                f"UPDATE tasks SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
                params,
            )
            if cursor.rowcount == 0:
                return None

            row = conn.execute(
                "SELECT id, text, completed, created_at, updated_at FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()

        return self._row_to_task(row) if row is not None else None

    def delete_task(self, user_id: int, task_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            )
            return cursor.rowcount > 0

    def clear_tasks(self, user_id: int) -> int:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE user_id = ?", (user_id,))
            return cursor.rowcount

    @staticmethod
    def _row_to_contact(row: sqlite3.Row) -> dict:
        data = {
            "id": row["id"],
            "user_id": row["user_id"],
            "name": row["name"],
            "email": row["email"],
            "subject": row["subject"],
            "message": row["message"],
            "status": row["status"],
            "admin_note": row["admin_note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if "username" in row.keys():
            data["username"] = row["username"]
        return data

    def create_contact_message(
        self,
        *,
        user_id: int | None,
        name: object,
        email: object,
        subject: object,
        message: object,
    ) -> dict:
        clean_name = validate_bounded_text(name, "Name", 1, MAX_CONTACT_NAME_LEN)
        clean_email = validate_email(email)
        clean_subject = validate_bounded_text(subject, "Subject", 2, MAX_CONTACT_SUBJECT_LEN)
        clean_message = validate_bounded_text(message, "Message", 5, MAX_CONTACT_MESSAGE_LEN)
        now = iso_utc(utc_now())

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO contact_messages
                    (user_id, name, email, subject, message, status, admin_note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'new', '', ?, ?)
                """,
                (user_id, clean_name, clean_email, clean_subject, clean_message, now, now),
            )
            row = conn.execute(
                """
                SELECT cm.*, u.username
                FROM contact_messages cm
                LEFT JOIN users u ON u.id = cm.user_id
                WHERE cm.id = ?
                """,
                (cursor.lastrowid,),
            ).fetchone()

        return self._row_to_contact(row)

    def list_contact_messages_for_user(self, user_id: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, name, email, subject, message, status, admin_note, created_at, updated_at
                FROM contact_messages
                WHERE user_id = ?
                ORDER BY created_at DESC, id DESC
                """,
                (user_id,),
            ).fetchall()
        return [self._row_to_contact(r) for r in rows]

    def get_admin_stats(self) -> dict:
        with self._connect() as conn:
            user_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_users,
                    COALESCE(SUM(CASE WHEN role = 'admin' THEN 1 ELSE 0 END), 0) AS total_admins
                FROM users
                """
            ).fetchone()
            task_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_tasks,
                    COALESCE(SUM(CASE WHEN completed = 1 THEN 1 ELSE 0 END), 0) AS completed_tasks
                FROM tasks
                """
            ).fetchone()
            msg_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_messages,
                    COALESCE(SUM(CASE WHEN status = 'new' THEN 1 ELSE 0 END), 0) AS new_messages,
                    COALESCE(SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END), 0) AS in_progress_messages,
                    COALESCE(SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END), 0) AS resolved_messages
                FROM contact_messages
                """
            ).fetchone()

        total_tasks = int(task_row["total_tasks"])
        completed_tasks = int(task_row["completed_tasks"])
        return {
            "total_users": int(user_row["total_users"]),
            "total_admins": int(user_row["total_admins"]),
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "pending_tasks": total_tasks - completed_tasks,
            "total_messages": int(msg_row["total_messages"]),
            "new_messages": int(msg_row["new_messages"]),
            "in_progress_messages": int(msg_row["in_progress_messages"]),
            "resolved_messages": int(msg_row["resolved_messages"]),
        }

    def list_users_admin(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    u.id,
                    u.username,
                    u.role,
                    u.created_at,
                    (SELECT COUNT(*) FROM tasks t WHERE t.user_id = u.id) AS task_count,
                    (SELECT COUNT(*) FROM tasks t WHERE t.user_id = u.id AND t.completed = 1) AS completed_count,
                    (SELECT COUNT(*) FROM contact_messages cm WHERE cm.user_id = u.id) AS message_count
                FROM users u
                ORDER BY u.id ASC
                """
            ).fetchall()

        return [
            {
                "id": row["id"],
                "username": row["username"],
                "role": row["role"],
                "created_at": row["created_at"],
                "task_count": int(row["task_count"]),
                "completed_count": int(row["completed_count"]),
                "message_count": int(row["message_count"]),
            }
            for row in rows
        ]

    def update_user_role(self, target_user_id: int, role: object, acting_admin_id: int) -> dict | None:
        if not isinstance(role, str) or role not in VALID_ROLES:
            raise ValidationError("Role must be 'user' or 'admin'.")
        if target_user_id == acting_admin_id and role != "admin":
            raise ConflictError("You cannot demote your own admin account.")

        with self._connect() as conn:
            target = conn.execute(
                "SELECT id, username, role, created_at FROM users WHERE id = ?",
                (target_user_id,),
            ).fetchone()
            if target is None:
                return None

            if target["role"] == "admin" and role != "admin":
                admin_count = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin'"
                ).fetchone()["cnt"]
                if int(admin_count) <= 1:
                    raise ConflictError("At least one admin account is required.")

            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, target_user_id))
            updated = conn.execute(
                """
                SELECT
                    u.id,
                    u.username,
                    u.role,
                    u.created_at,
                    (SELECT COUNT(*) FROM tasks t WHERE t.user_id = u.id) AS task_count,
                    (SELECT COUNT(*) FROM tasks t WHERE t.user_id = u.id AND t.completed = 1) AS completed_count,
                    (SELECT COUNT(*) FROM contact_messages cm WHERE cm.user_id = u.id) AS message_count
                FROM users u
                WHERE u.id = ?
                """,
                (target_user_id,),
            ).fetchone()

        return {
            "id": updated["id"],
            "username": updated["username"],
            "role": updated["role"],
            "created_at": updated["created_at"],
            "task_count": int(updated["task_count"]),
            "completed_count": int(updated["completed_count"]),
            "message_count": int(updated["message_count"]),
        }

    def delete_user_admin(self, target_user_id: int, acting_admin_id: int) -> bool:
        if target_user_id == acting_admin_id:
            raise ConflictError("You cannot delete your own active admin account.")

        with self._connect() as conn:
            target = conn.execute(
                "SELECT id, role FROM users WHERE id = ?",
                (target_user_id,),
            ).fetchone()
            if target is None:
                return False
            if target["role"] == "admin":
                admin_count = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin'"
                ).fetchone()["cnt"]
                if int(admin_count) <= 1:
                    raise ConflictError("Cannot delete the last admin account.")

            cursor = conn.execute("DELETE FROM users WHERE id = ?", (target_user_id,))
            return cursor.rowcount > 0

    def list_all_contact_messages(self, status_filter: str | None = None) -> list[dict]:
        query = """
            SELECT cm.*, u.username
            FROM contact_messages cm
            LEFT JOIN users u ON u.id = cm.user_id
        """
        params: list[object] = []
        if status_filter and status_filter != "all":
            if status_filter not in VALID_CONTACT_STATUSES:
                raise ValidationError("Invalid status filter.")
            query += " WHERE cm.status = ?"
            params.append(status_filter)

        query += " ORDER BY cm.created_at DESC, cm.id DESC"

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_contact(r) for r in rows]

    def update_contact_message(
        self,
        message_id: int,
        *,
        status: object = None,
        admin_note: object = None,
    ) -> dict | None:
        updates: list[str] = []
        params: list[object] = []

        if status is not None:
            if not isinstance(status, str) or status not in VALID_CONTACT_STATUSES:
                raise ValidationError("Status must be 'new', 'in_progress', or 'resolved'.")
            updates.append("status = ?")
            params.append(status)

        if admin_note is not None:
            if not isinstance(admin_note, str):
                raise ValidationError("Admin note must be a string.")
            cleaned_note = admin_note.strip()
            if len(cleaned_note) > MAX_ADMIN_NOTE_LEN:
                raise ValidationError(
                    f"Admin note must be at most {MAX_ADMIN_NOTE_LEN} characters."
                )
            updates.append("admin_note = ?")
            params.append(cleaned_note)

        if not updates:
            raise ValidationError("No fields provided to update.")

        now = iso_utc(utc_now())
        updates.append("updated_at = ?")
        params.append(now)
        params.append(message_id)

        with self._connect() as conn:
            cursor = conn.execute(
                f"UPDATE contact_messages SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            if cursor.rowcount == 0:
                return None

            row = conn.execute(
                """
                SELECT cm.*, u.username
                FROM contact_messages cm
                LEFT JOIN users u ON u.id = cm.user_id
                WHERE cm.id = ?
                """,
                (message_id,),
            ).fetchone()

        return self._row_to_contact(row) if row is not None else None

    def delete_contact_message(self, message_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM contact_messages WHERE id = ?", (message_id,))
            return cursor.rowcount > 0

    def list_all_tasks_admin(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.id, t.user_id, u.username, t.text, t.completed, t.created_at, t.updated_at
                FROM tasks t
                JOIN users u ON u.id = t.user_id
                ORDER BY t.updated_at DESC, t.created_at DESC
                """
            ).fetchall()

        return [
            {
                "id": row["id"],
                "user_id": row["user_id"],
                "username": row["username"],
                "text": row["text"],
                "completed": bool(row["completed"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def delete_task_admin(self, task_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cursor.rowcount > 0
