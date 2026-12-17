"""Focused API checks for Sage Tutor.

Run with: .venv/Scripts/python.exe -m pytest -q
The tests use a PostgreSQL test database from TEST_DATABASE_URL, the
in-memory cache fallback, and a fake tutor. They never call Gemini.

Set TEST_DATABASE_URL to a disposable Neon/Postgres database before running
these tests. The fixture deletes all rows in that database.
"""

from __future__ import annotations

import os

import pytest

# Configure the app before importing it.
# Only TEST_DATABASE_URL is used, so a real DATABASE_URL in .env is never touched.
_TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()
os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
os.environ["JWT_SECRET"] = "test-secret-that-is-long-enough-for-tests"
os.environ["GEMINI_API_KEY"] = ""
os.environ["REDIS_URL"] = ""
os.environ["CACHE_TTL_SECONDS"] = "3600"

from fastapi.testclient import TestClient  # noqa: E402

from app import main as main_module  # noqa: E402
from app.tutor import TutorNotConfiguredError  # noqa: E402

pytestmark = pytest.mark.skipif(
    not _TEST_DATABASE_URL,
    reason="Set TEST_DATABASE_URL to a disposable Postgres database to run these tests.",
)


@pytest.fixture()
def client():
    with TestClient(main_module.app) as test_client:
        with main_module.database.db_connection() as connection:
            connection.execute("TRUNCATE TABLE messages, users RESTART IDENTITY CASCADE")
        main_module.cache.clear_memory()
        yield test_client


@pytest.fixture()
def fake_tutor(monkeypatch):
    calls: list[dict] = []

    async def answer(question: str, history: list[dict]) -> str:
        calls.append({"question": question, "history": list(history)})
        return f"Tutor answer for: {question}"

    monkeypatch.setattr(main_module.tutor, "answer", answer)
    return calls


def register(client: TestClient, username: str = "maya", password: str = "learn12345"):
    return client.post(
        "/api/auth/register",
        json={"username": username, "password": password},
    )


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_health_and_frontend_are_served(client: TestClient):
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["cache"] == "memory"
    assert body["gemini_configured"] is False

    page = client.get("/")
    assert page.status_code == 200
    assert "Sage Tutor" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


def test_register_login_and_me(client: TestClient):
    created = register(client)
    assert created.status_code == 201
    data = created.json()
    assert data["token_type"] == "bearer"
    assert data["user"]["username"] == "maya"
    assert "password" not in data["user"]

    duplicate = register(client, username="MAYA")
    assert duplicate.status_code == 409
    assert "already taken" in duplicate.json()["detail"]

    wrong = client.post(
        "/api/auth/login", json={"username": "maya", "password": "wrong-password"}
    )
    assert wrong.status_code == 401

    logged_in = client.post(
        "/api/auth/login", json={"username": "Maya", "password": "learn12345"}
    )
    assert logged_in.status_code == 200
    token = logged_in.json()["access_token"]

    me = client.get("/api/auth/me", headers=auth_header(token))
    assert me.status_code == 200
    assert me.json()["username"] == "maya"

    # Passwords must never be stored in plain text.
    with main_module.database.db_connection() as connection:
        stored = main_module.database.get_user_by_username(connection, "maya")
    assert stored is not None
    assert stored["password_hash"] != "learn12345"
    assert stored["password_hash"].startswith("$2")


def test_register_validation_messages(client: TestClient):
    short = register(client, username="ab", password="learn12345")
    assert short.status_code == 422
    assert "Username" in short.json()["detail"]

    bad_chars = register(client, username="maya learns!", password="learn12345")
    assert bad_chars.status_code == 422

    short_password = register(client, username="maya", password="short")
    assert short_password.status_code == 422
    assert "at least 8" in short_password.json()["detail"]


def test_chat_requires_login(client: TestClient):
    response = client.post("/api/chat", json={"message": "What is 2 + 2?"})
    assert response.status_code == 401

    bad_token = client.get("/api/chat/history", headers=auth_header("not-a-real-token"))
    assert bad_token.status_code == 401


def test_chat_uses_cache_and_saves_history(client: TestClient, fake_tutor):
    token = register(client).json()["access_token"]
    headers = auth_header(token)

    first = client.post("/api/chat", json={"message": "What is 2 + 2?"}, headers=headers)
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["answer"] == "Tutor answer for: What is 2 + 2?"
    assert first_data["cached"] is False
    assert len(fake_tutor) == 1

    # Start a fresh chat, then repeat the question with different casing and spacing.
    # The cache key is the same (model + normalized question + empty context).
    assert client.delete("/api/chat/history", headers=headers).status_code == 204
    second = client.post(
        "/api/chat", json={"message": "  what is   2 + 2?  "}, headers=headers
    )
    assert second.status_code == 200
    assert second.json()["cached"] is True
    assert second.json()["answer"] == first_data["answer"]
    assert len(fake_tutor) == 1

    history = client.get("/api/chat/history", headers=headers)
    assert history.status_code == 200
    messages = history.json()["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "what is   2 + 2?"
    assert messages[1]["content"] == first_data["answer"]

    # A follow-up sees earlier messages and is not answered from the first cache key.
    follow_up = client.post("/api/chat", json={"message": "Why?"}, headers=headers)
    assert follow_up.status_code == 200
    assert follow_up.json()["cached"] is False
    assert len(fake_tutor) == 2
    assert len(fake_tutor[1]["history"]) == 2

    cleared = client.delete("/api/chat/history", headers=headers)
    assert cleared.status_code == 204
    assert client.get("/api/chat/history", headers=headers).json()["messages"] == []


def test_history_is_private_to_each_user(client: TestClient, fake_tutor):
    maya_token = register(client, username="maya").json()["access_token"]
    leo_token = register(client, username="leo").json()["access_token"]

    client.post("/api/chat", json={"message": "Maya's question"}, headers=auth_header(maya_token))

    maya_history = client.get("/api/chat/history", headers=auth_header(maya_token)).json()
    leo_history = client.get("/api/chat/history", headers=auth_header(leo_token)).json()
    assert len(maya_history["messages"]) == 2
    assert leo_history["messages"] == []

    # Leo's chat is saved only under Leo's account.
    leo_chat = client.post(
        "/api/chat", json={"message": "Leo's question"}, headers=auth_header(leo_token)
    )
    assert leo_chat.status_code == 200

    maya_history = client.get("/api/chat/history", headers=auth_header(maya_token)).json()
    leo_history = client.get("/api/chat/history", headers=auth_header(leo_token)).json()
    assert len(maya_history["messages"]) == 2
    assert [message["content"] for message in leo_history["messages"]] == [
        "Leo's question",
        "Tutor answer for: Leo's question",
    ]


def test_empty_question_is_rejected(client: TestClient):
    token = register(client).json()["access_token"]
    headers = auth_header(token)

    empty = client.post("/api/chat", json={"message": "   "}, headers=headers)
    assert empty.status_code == 422
    assert empty.json()["detail"] == "Question cannot be empty."

    too_long = client.post("/api/chat", json={"message": "x" * 4001}, headers=headers)
    assert too_long.status_code == 422
    assert "4000" in too_long.json()["detail"]


def test_missing_gemini_key_gives_clear_error(client: TestClient, monkeypatch):
    async def not_configured(question: str, history: list[dict]) -> str:
        raise TutorNotConfiguredError(
            "The AI tutor is not configured yet. Add GEMINI_API_KEY to the server .env file and restart."
        )

    monkeypatch.setattr(main_module.tutor, "answer", not_configured)
    token = register(client).json()["access_token"]
    headers = auth_header(token)

    response = client.post("/api/chat", json={"message": "Hello"}, headers=headers)
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]

    # A failed answer must not be saved to history.
    assert client.get("/api/chat/history", headers=headers).json()["messages"] == []
