"""FastAPI application: auth, chat, static frontend."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from . import database
from .cache import CacheService, make_cache_key
from .config import BASE_DIR, DEFAULT_JWT_SECRET, settings
from .database import UsernameTakenError
from .schemas import (
    AuthResponse,
    ChatRequest,
    ChatResponse,
    HealthResponse,
    HistoryResponse,
    LoginRequest,
    MessageOut,
    RegisterRequest,
    UserOut,
)
from .security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from .tutor import GeminiTutor, TutorNotConfiguredError, TutorUpstreamError

logger = logging.getLogger("sage_tutor")

STATIC_DIR = BASE_DIR / "app" / "static"
cache = CacheService(settings.redis_url)
tutor = GeminiTutor(
    settings.gemini_api_key,
    settings.gemini_model,
    fallback_api_key=settings.openrouter_api_key,
    fallback_model=settings.openrouter_model,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    await cache.connect()
    if settings.jwt_secret == DEFAULT_JWT_SECRET:
        logger.warning(
            "JWT_SECRET is using the development default. Set a strong secret in .env before sharing this app."
        )
    logger.info(
        "Sage Tutor started. Gemini configured: %s. Cache backend: %s.",
        tutor.is_configured,
        cache.backend,
    )
    yield
    await cache.close()


app = FastAPI(
    title="Sage Tutor",
    description="AI tutor with JWT login, Neon Postgres chat history, Gemini answers, and a Redis cache.",
    version="1.0.0",
    lifespan=lifespan,
)


def _friendly_validation_message(error: dict[str, Any]) -> str:
    location = [
        str(part)
        for part in error.get("loc", ())
        if part not in ("body", "query", "path", "header")
    ]
    field = location[-1] if location else ""
    error_type = error.get("type", "")
    message = error.get("msg", "Invalid input.")
    if message.startswith("Value error, "):
        message = message[len("Value error, ") :]

    if field == "username":
        if error_type == "missing":
            return "Username is required."
        if error_type == "string_too_short":
            return "Username must be at least 3 characters."
        if error_type == "string_too_long":
            return "Username must be 30 characters or fewer."
        if error_type == "string_pattern_mismatch":
            return "Username can use 3-30 letters, numbers, dots, dashes, or underscores."
        return message

    if field == "password":
        if error_type == "missing":
            return "Password is required."
        if error_type == "string_too_short":
            return "Password must be at least 8 characters."
        if error_type == "string_too_long":
            return "Password is too long."
        return message

    if field == "message":
        if error_type == "missing":
            return "Type a question first."
        if error_type == "string_too_long":
            return "Question must be 4000 characters or fewer."
        return message

    return message


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = exc.errors()
    detail = _friendly_validation_message(errors[0]) if errors else "Invalid input."
    return JSONResponse(status_code=422, content={"detail": detail})


bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> dict[str, Any]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Please log in to continue.")

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise _unauthorized("Your session is not valid. Please log in again.") from exc

    with database.db_connection() as connection:
        user = database.get_user_by_id(connection, user_id)
    if user is None:
        raise _unauthorized("Your session is not valid. Please log in again.")
    return user


CurrentUser = Annotated[dict[str, Any], Depends(get_current_user)]


# --- Auth -----------------------------------------------------------------


@app.post(
    "/api/auth/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: RegisterRequest) -> AuthResponse:
    password_hash = hash_password(payload.password)
    try:
        with database.db_connection() as connection:
            user = database.create_user(connection, payload.username, password_hash)
    except UsernameTakenError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That username is already taken. Try another one.",
        ) from exc

    token = create_access_token(user["id"], user["username"])
    return AuthResponse(access_token=token, user=UserOut(**user))


@app.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest) -> AuthResponse:
    with database.db_connection() as connection:
        row = database.get_user_by_username(connection, payload.username)

    if row is None or not verify_password(payload.password, row["password_hash"]):
        raise _unauthorized("Incorrect username or password.")

    user = UserOut(id=row["id"], username=row["username"], created_at=row["created_at"])
    token = create_access_token(user.id, user.username)
    return AuthResponse(access_token=token, user=user)


@app.get("/api/auth/me", response_model=UserOut)
def me(current_user: CurrentUser) -> UserOut:
    return UserOut(**current_user)


# --- Chat -----------------------------------------------------------------


@app.get("/api/chat/history", response_model=HistoryResponse)
def get_chat_history(current_user: CurrentUser) -> HistoryResponse:
    with database.db_connection() as connection:
        messages = database.get_messages(
            connection, current_user["id"], settings.ui_history_messages
        )
    return HistoryResponse(messages=[MessageOut(**message) for message in messages])


@app.post("/api/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, current_user: CurrentUser) -> ChatResponse:
    user_id = current_user["id"]
    with database.db_connection() as connection:
        history = database.get_messages(
            connection, user_id, settings.tutor_history_messages
        )

    cache_key = make_cache_key(payload.message, history, settings.gemini_model)
    answer = await cache.get(cache_key)
    cached = answer is not None

    if answer is None:
        try:
            answer = await tutor.answer(payload.message, history)
        except TutorNotConfiguredError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        except TutorUpstreamError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        await cache.set(cache_key, answer, settings.cache_ttl_seconds)

    with database.db_connection() as connection:
        user_message = database.add_message(connection, user_id, "user", payload.message)
        assistant_message = database.add_message(connection, user_id, "assistant", answer)

    return ChatResponse(
        answer=answer,
        cached=cached,
        user_message=MessageOut(**user_message),
        assistant_message=MessageOut(**assistant_message),
    )


@app.patch("/api/chat/messages/{message_id}", response_model=ChatResponse)
async def edit_chat_message(
    message_id: int, payload: ChatRequest, current_user: CurrentUser
) -> ChatResponse:
    user_id = current_user["id"]
    with database.db_connection() as connection:
        existing = database.get_message(connection, user_id, message_id)
        if existing is None or existing["role"] != "user":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="That question was not found.",
            )
        history = database.get_messages_before(
            connection, user_id, message_id, settings.tutor_history_messages
        )

    cache_key = make_cache_key(payload.message, history, settings.gemini_model)
    answer = await cache.get(cache_key)
    cached = answer is not None

    if answer is None:
        try:
            answer = await tutor.answer(payload.message, history)
        except TutorNotConfiguredError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        except TutorUpstreamError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
        await cache.set(cache_key, answer, settings.cache_ttl_seconds)

    with database.db_connection() as connection:
        updated = database.update_user_message(
            connection, user_id, message_id, payload.message
        )
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="That question was not found.",
            )
        assistant_message = database.add_message(connection, user_id, "assistant", answer)

    return ChatResponse(
        answer=answer,
        cached=cached,
        user_message=MessageOut(**updated),
        assistant_message=MessageOut(**assistant_message),
    )


@app.delete("/api/chat/history", status_code=status.HTTP_204_NO_CONTENT)
def clear_chat_history(current_user: CurrentUser) -> Response:
    with database.db_connection() as connection:
        database.clear_messages(connection, current_user["id"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Meta and frontend ------------------------------------------------------


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        gemini_configured=tutor.is_configured,
        model=settings.gemini_model,
        cache=cache.backend,
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
