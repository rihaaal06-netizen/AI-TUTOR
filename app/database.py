"""PostgreSQL (Neon) helpers for users and chat messages."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import psycopg
from psycopg import Connection
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower ON users (lower(username));

CREATE TABLE IF NOT EXISTS messages (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages(user_id, id);
"""


class UsernameTakenError(Exception):
    """Raised when a username is already registered."""


@contextmanager
def db_connection() -> Iterator[Connection[Any]]:
    if not settings.database_url:
        raise RuntimeError(
            "DATABASE_URL is not set. Add your Neon Postgres connection string to .env."
        )
    # prepare_threshold=None keeps the connection pooler on Neon happy.
    with psycopg.connect(
        settings.database_url,
        row_factory=dict_row,
        connect_timeout=10,
        prepare_threshold=None,
    ) as connection:
        yield connection


def init_db() -> None:
    with db_connection() as connection:
        for statement in SCHEMA.split(";"):
            if statement.strip():
                connection.execute(statement)


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
    return str(value)


def _public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "created_at": _iso(row["created_at"]),
    }


def create_user(
    connection: Connection[Any], username: str, password_hash: str
) -> dict[str, Any]:
    try:
        row = connection.execute(
            """
            INSERT INTO users (username, password_hash)
            VALUES (%s, %s)
            RETURNING id, username, created_at
            """,
            (username, password_hash),
        ).fetchone()
    except UniqueViolation as exc:
        raise UsernameTakenError(username) from exc

    if row is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Newly created user could not be loaded.")
    return _public_user(row)


def get_user_by_id(
    connection: Connection[Any], user_id: int
) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT id, username, created_at FROM users WHERE id = %s",
        (user_id,),
    ).fetchone()
    return _public_user(row) if row else None


def get_user_by_username(
    connection: Connection[Any], username: str
) -> dict[str, Any] | None:
    """Return the user row including password_hash for authentication."""
    row = connection.execute(
        "SELECT id, username, password_hash, created_at FROM users WHERE lower(username) = lower(%s)",
        (username,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "password_hash": row["password_hash"],
        "created_at": _iso(row["created_at"]),
    }


def _message_from_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "role": row["role"],
        "content": row["content"],
        "created_at": _iso(row["created_at"]),
    }


def add_message(
    connection: Connection[Any], user_id: int, role: str, content: str
) -> dict[str, Any]:
    row = connection.execute(
        """
        INSERT INTO messages (user_id, role, content)
        VALUES (%s, %s, %s)
        RETURNING id, role, content, created_at
        """,
        (user_id, role, content),
    ).fetchone()
    if row is None:  # pragma: no cover - defensive guard
        raise RuntimeError("Newly created message could not be loaded.")
    return _message_from_row(row)


def get_messages(
    connection: Connection[Any], user_id: int, limit: int
) -> list[dict[str, Any]]:
    """Return up to the newest `limit` messages for one user, oldest first."""
    if limit <= 0:
        return []
    rows = connection.execute(
        """
        SELECT id, role, content, created_at
        FROM messages
        WHERE id IN (
            SELECT id FROM messages WHERE user_id = %s ORDER BY id DESC LIMIT %s
        )
        ORDER BY id ASC
        """,
        (user_id, limit),
    ).fetchall()
    return [_message_from_row(row) for row in rows]


def get_message(
    connection: Connection[Any], user_id: int, message_id: int
) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT id, role, content, created_at FROM messages WHERE id = %s AND user_id = %s",
        (message_id, user_id),
    ).fetchone()
    return _message_from_row(row) if row else None


def get_messages_before(
    connection: Connection[Any], user_id: int, message_id: int, limit: int
) -> list[dict[str, Any]]:
    """Return up to the newest `limit` messages for one user before `message_id`."""
    if limit <= 0:
        return []
    rows = connection.execute(
        """
        SELECT id, role, content, created_at
        FROM messages
        WHERE id IN (
            SELECT id FROM messages
            WHERE user_id = %s AND id < %s
            ORDER BY id DESC LIMIT %s
        )
        ORDER BY id ASC
        """,
        (user_id, message_id, limit),
    ).fetchall()
    return [_message_from_row(row) for row in rows]


def update_user_message(
    connection: Connection[Any], user_id: int, message_id: int, content: str
) -> dict[str, Any] | None:
    """Update a user's question and remove the replies that followed it."""
    row = connection.execute(
        "SELECT id, role FROM messages WHERE id = %s AND user_id = %s",
        (message_id, user_id),
    ).fetchone()
    if row is None or row["role"] != "user":
        return None
    connection.execute(
        "DELETE FROM messages WHERE user_id = %s AND id > %s", (user_id, message_id)
    )
    connection.execute(
        "UPDATE messages SET content = %s WHERE id = %s AND user_id = %s",
        (content, message_id, user_id),
    )
    return get_message(connection, user_id, message_id)


def clear_messages(connection: Connection[Any], user_id: int) -> int:
    cursor = connection.execute(
        "DELETE FROM messages WHERE user_id = %s", (user_id,)
    )
    return cursor.rowcount
