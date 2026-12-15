"""SQLite database and authentication/task persistence for ToDoList."""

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
MIN_PASSWORD_LEN = 6
MAX_PASSWORD_LEN = 128
MAX_TASK_LEN = 500
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


class ValidationError(ValueError):
    """Raised when user input fails validation."""


class ConflictError(ValueError):
    """Raised when creating a duplicate resource (e.g. existing username)."""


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


class Database:
    """Thread-safe SQLite repository for users, sessions, and tasks."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_path = os.environ.get("TODOLIST_DB")
        resolved = Path(db_path) if db_path is not None else Path(env_path) if env_path else DEFAULT_DB_PATH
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

                CREATE INDEX IF NOT EXISTS idx_tasks_user_pos
                    ON tasks(user_id, position, created_at);
                CREATE INDEX IF NOT EXISTS idx_sessions_user
                    ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_expires
                    ON sessions(expires_at);
                """
            )

    def create_user(self, username: object, password: object) -> dict:
        clean_username = validate_username(username)
        clean_password = validate_password(password)
        pw_hash = hash_password(clean_password)
        now = iso_utc(utc_now())

        with self._connect() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (clean_username, pw_hash, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("That username is already taken.") from exc

            user_id = cursor.lastrowid
            return {"id": user_id, "username": clean_username, "created_at": now}

    def authenticate_user(self, username: object, password: object) -> dict:
        if not isinstance(username, str) or not isinstance(password, str):
            raise AuthenticationError("Invalid username or password.")
        clean_username = username.strip()
        if not clean_username or not password:
            raise AuthenticationError("Invalid username or password.")

        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, password_hash, created_at FROM users WHERE username = ?",
                (clean_username,),
            ).fetchone()

        if row is None or not verify_password(password, row["password_hash"]):
            raise AuthenticationError("Invalid username or password.")

        return {
            "id": row["id"],
            "username": row["username"],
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
                SELECT u.id, u.username, u.created_at, s.expires_at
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
