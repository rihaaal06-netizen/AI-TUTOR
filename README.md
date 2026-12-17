# Sage Tutor

A small AI tutor web app. Students create an account, log in, ask questions, and get step-by-step answers from Google Gemini. Chat history is saved per user in Neon Postgres, and repeated answers are cached in Redis.

## Features

- **FastAPI backend** with JSON endpoints and interactive docs at `/docs`.
- **HTML/CSS/JavaScript frontend** served by the same app. No build step.
- **User accounts** with bcrypt password hashing and JWT bearer tokens.
- **Neon Postgres chat history** for each user. A user can start a new chat to clear it.
- **Gemini tutor** via the `google-genai` SDK. The default model is `gemini-3.5-flash`.
- **OpenRouter fallback tutor** used when Gemini fails. Default model: `nvidia/nemotron-3.5-decision-8b:free`.
- **Redis answer cache** keyed by model, question, and recent conversation context. If Redis is not reachable, the app falls back to an in-memory cache so it still works.
- **Responsive layout** for desktop, tablet, and phone screens.

## Quick start

Use Python 3.11 or newer. These steps use Windows Git Bash; on macOS/Linux use `python3` and `.venv/bin/python`.

```bash
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and set at least:

```dotenv
GEMINI_API_KEY=your-google-ai-studio-key
JWT_SECRET=some-long-random-string
DATABASE_URL=postgresql://user:password@host/dbname?sslmode=require
```

Get a Neon Postgres database at <https://neon.com>. In the Neon console, open your project, click **Connect**, and copy the connection string. Paste it as `DATABASE_URL` in `.env`. The app creates its tables on startup.

Get a Gemini API key at <https://aistudio.google.com/apikey>. Generate a JWT secret with:

```bash
.venv/Scripts/python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

Start the app:

```bash
.venv/Scripts/python.exe -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. Create an account, then ask a question. API docs are at <http://127.0.0.1:8000/docs>.

The app starts even without `GEMINI_API_KEY`. In that case the header shows **Setup needed**, and chat questions return a clear message until you add the key and restart. If `DATABASE_URL` is empty, account creation and chat history fail with a clear error until you set it.

## Redis

Redis is optional for local use, but it is the primary cache when available.

- Default `REDIS_URL` is `redis://localhost:6379/0`.
- Start a local Redis server, or point `REDIS_URL` at a hosted Redis instance.
- If Redis cannot be reached at startup, the server log warns once and uses an in-memory cache instead. The header tooltip shows which cache is active.
- Set `REDIS_URL=` (empty) to skip Redis completely.
- `CACHE_TTL_SECONDS` controls how long an answer stays cached. Default: 3600 seconds.

Cache keys include the model, the normalized question, and the recent history sent to Gemini. This prevents a cached answer for an earlier conversation from being used for an unrelated follow-up. Cached answers still count as new messages in the user's history and show a small **Cached** badge.

## Configuration

All values are read from environment variables or `.env`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | empty | Google Gemini API key. Required for answers. |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Gemini model name. |
| `OPENROUTER_API_KEY` | empty | OpenRouter API key. Required to enable the fallback tutor. |
| `OPENROUTER_MODEL` | `nvidia/nemotron-3.5-decision-8b:free` | OpenRouter fallback model name. |
| `JWT_SECRET` | dev default | Secret used to sign login tokens. Set a strong value. |
| `ACCESS_TOKEN_MINUTES` | `1440` | Login token lifetime in minutes. |
| `DATABASE_URL` | empty | Neon Postgres connection string, including `sslmode=require`. |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection URL. Empty disables Redis. |
| `CACHE_TTL_SECONDS` | `3600` | Answer cache lifetime. `0` disables writing to the cache. |
| `TUTOR_HISTORY_MESSAGES` | `12` | Recent messages sent to Gemini as context. |
| `UI_HISTORY_MESSAGES` | `200` | Recent messages returned to the browser. |

## API summary

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/auth/register` | No | Create an account. Returns a JWT and user info. |
| `POST` | `/api/auth/login` | No | Log in. Returns a JWT and user info. |
| `GET` | `/api/auth/me` | Bearer | Return the current user. |
| `GET` | `/api/chat/history` | Bearer | Return the current user's recent messages. |
| `POST` | `/api/chat` | Bearer | Ask the tutor a question. Saves the question and answer. |
| `PATCH` | `/api/chat/messages/{id}` | Bearer | Edit a question. Removes later messages and saves a new answer. |
| `DELETE` | `/api/chat/history` | Bearer | Clear the current user's chat history. |
| `GET` | `/api/health` | No | Show API status, model name, and active cache backend. |

Validation rules:

- Username: 3-30 characters using letters, numbers, dots, dashes, or underscores. Usernames are unique without regard to case.
- Password: 8-72 bytes. Stored only as a bcrypt hash.
- Question: 1-4000 characters after trimming.

## Project layout

```text
app/
  main.py         FastAPI routes, auth dependency, static file serving
  config.py       Settings loaded from .env
  database.py     Neon Postgres schema and queries
  security.py     bcrypt hashing and JWT helpers
  cache.py        Redis cache and in-memory fallback
  tutor.py        Gemini tutor service with OpenRouter fallback
  schemas.py      Pydantic request/response models
  static/
    index.html
    styles.css
    app.js
tests/
  test_app.py     Focused API checks with a fake tutor
requirements.txt
requirements-dev.txt
.env.example
```

## Tests

```bash
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.venv/Scripts/python.exe -m pytest -q
```

The tests use a Postgres test database from `TEST_DATABASE_URL` (the fixture deletes its rows), no Redis, and a fake tutor function. They do not call Gemini and do not need an API key. Use a separate Neon branch or database for tests, not your production database:

```bash
TEST_DATABASE_URL="postgresql://user:password@host/testdb?sslmode=require" .venv/Scripts/python.exe -m pytest -q
```

## Notes

- The JWT is stored in `localStorage`. For a public production deployment, prefer an HttpOnly cookie and add HTTPS, rate limiting, and CSRF protection.
- Do not commit `.env`. `.gitignore` already excludes it, the virtual environment, and the `data/` folder.
- The browser stores no chat history. It loads the signed-in user's history from the API.
