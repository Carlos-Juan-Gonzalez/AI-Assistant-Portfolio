# Personal AI Assistant

Backend for a personal assistant that reads and organises your Gmail inbox.
It pulls messages through the Gmail API, stores them in PostgreSQL and exposes
a REST API to list, categorise, archive and trash emails.

> **Status:** work in progress. The emails module and the Gmail integration are
> functional and tested; `auth`, the background `worker` and the `frontend` are
> placeholders (see the README in each folder).

## Tech stack

- **Python 3.11+**, **FastAPI**, **Pydantic v2**
- **SQLAlchemy 2 (async)** + **asyncpg**, **Alembic** migrations
- **PostgreSQL 17** (Docker Compose)
- **httpx** for the async Gmail client (OAuth 2.0 with automatic token refresh)
- **pytest** + **pytest-asyncio**, **ruff**, **mypy**, managed with **uv**

## Project structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI app (main.py), shared deps, error handlers, /api/v1 router
│   │   ├── core/           # settings, logging, base domain exceptions
│   │   ├── db/             # declarative base, async engine/session factory, generic repository
│   │   ├── integrations/
│   │   │   ├── claude_agent/ # Claude Agent SDK connection, per-user sessions
│   │   │   └── gmail/      # OAuth token manager, async Gmail client, authorize script
│   │   ├── modules/
│   │   │   ├── emails/     # models, schemas, repository, service, router
│   │   │   └── auth/       # work in progress
│   │   ├── worker/         # work in progress
│   │   ├── alembic/        # migrations
│   │   └── test/           # unit and integration tests
│   ├── docker-compose.yml
│   ├── Dockerfile
│   └── pyproject.toml
├── frontend/               # work in progress
├── data/                   # Claude agent config, per-user workspaces and sessions (git-ignored)
└── secrets/                # Google OAuth files (git-ignored)
```

Each module follows the same layering: **router → service → repository → model**.
Dependencies are injected with `Annotated[..., Depends(...)]`; a single session
factory and a single Gmail client are created in the app lifespan and shared.
Business errors are domain exceptions translated to HTTP responses in
`app/api/errors.py` (404, 409, 502).

## Getting started

### Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Docker Compose
- [uv](https://docs.astral.sh/uv/) (installs Python dependencies and runs tools)

### 1. Configure the environment

```bash
cd backend
cp .env.example .env        # then edit the values (at least POSTGRES_PASSWORD and DATABASE_URL)
uv sync                     # install dependencies, including dev tools
```

### 2. Set up Gmail access

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project
   and enable the **Gmail API**.
2. Configure the OAuth consent screen and add your Google account as a test user.
3. Create an **OAuth client ID** of type **Desktop app**, download the JSON and save
   it as `secrets/credentials.json` (at the repository root).
4. Authorize the app once (opens the browser) — this creates `secrets/token.json`:

   ```bash
   cd backend
   uv run python -m app.integrations.gmail.authorize
   ```

The app requests the `gmail.modify` scope (read messages, change labels, move to
trash; no permanent deletion). The access token is refreshed automatically.

> While the OAuth app is in **Testing** mode, Google expires refresh tokens after
> 7 days. Run the authorize script again, or publish the app, if you get
> `GmailNotAuthorized`.

### 3. Set up Claude (Agent SDK)

The assistant talks to Claude through the
[Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk). Set **one** of
these in `backend/.env`:

| Variable | Use it with | Billing |
| --- | --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN` | A Claude Pro/Max subscription. Generate it with `claude setup-token`. | Included in the subscription (subject to its usage limits) |
| `ANTHROPIC_API_KEY` | A Claude Console account. Create a key at <https://platform.claude.com>. | Pay per token on the API |

If both are set, `CLAUDE_CODE_OAUTH_TOKEN` is used, so the API key is never
billed by accident. Optional: `CLAUDE_AGENT_MODEL` (model override) and
`CLAUDE_AGENT_DATA_DIR` (default `../data/claude_agent`).

Check the connection (sends one short prompt):

```bash
cd backend
uv run python -m app.integrations.claude_agent.check
```

Each user gets their own workspace under `data/claude_agent/users/<user_id>/`,
and sessions are stored per workspace: a session can only be resumed, read or
deleted by the user that created it. In Docker, `data/` lives in the
`personal-ai-claude-agent-data` volume.

### 4. Run with Docker

```bash
cd backend
docker compose up --build -d
docker compose exec api uv run --no-sync alembic upgrade head
```

- API: <http://localhost:8000>
- Interactive docs: <http://localhost:8000/docs>

`secrets/` is mounted into the container so token refreshes are persisted.

### Running on the host (optional)

`DATABASE_URL` in `.env` points to the compose host `db`, which only resolves
inside Docker. To run the API or Alembic directly on your machine, start only the
database and override the host:

```bash
cd backend
docker compose up -d db
export DATABASE_URL="$(grep ^DATABASE_URL .env | cut -d= -f2- | sed 's/@db:/@localhost:/')"
uv run alembic upgrade head
uv run uvicorn app.api.main:app --reload
```

## API

All endpoints are under `/api/v1`. Full schema at `/docs`.

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Liveness check |
| GET | `/health/db` | Database connectivity check |
| GET | `/api/v1/emails/gmail/messages` | Latest Gmail messages (`limit`, `query`, `label`) |
| GET | `/api/v1/emails/gmail/messages/{gmail_id}` | Read a Gmail message (text/plain decoded) |
| DELETE | `/api/v1/emails/gmail/messages/{gmail_id}` | Move a Gmail message to trash |
| POST | `/api/v1/emails` | Store an email |
| GET | `/api/v1/emails` | List stored emails (`category`, `offset`, `limit`) |
| GET | `/api/v1/emails/{id}` | Get a stored email |
| PATCH | `/api/v1/emails/{id}/category` | Change its Gmail category |
| POST | `/api/v1/emails/{id}/archive` | Archive (remove `INBOX`) |
| DELETE | `/api/v1/emails/{id}` | Delete a stored email |

Example:

```bash
curl "http://localhost:8000/api/v1/emails/gmail/messages?limit=5&query=is:unread"
```

## Development

Run from `backend/`:

```bash
uv run pytest          # unit + integration tests
uv run ruff check app  # lint
uv run mypy app        # type check
```

Integration tests need the database container running (`docker compose up -d db`).
They use a separate database (`<POSTGRES_DB>_test`, created automatically) and
never touch your real data; Gmail is replaced by an in-memory fake.

New migration after changing models (on the host, with the `DATABASE_URL`
override from [Running on the host](#running-on-the-host-optional)):

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```
