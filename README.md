# Personal AI Assistant

Portfolio and personal assistant. The backend reads and organises your Gmail
inbox: it pulls messages through the Gmail API, stores them in PostgreSQL and
exposes a REST API to list, categorise, archive and trash emails. The frontend
is a monorepo for the web client (and, later, desktop and mobile clients).

> **Status:** work in progress. The emails module, the Gmail integration, the
> Claude Agent SDK connection and the email triage pipeline (keyword rules +
> classification agent) are implemented and tested. The triage pipeline is not
> wired to a route or worker yet; `auth` and the background `worker` are
> placeholders. The web frontend has its structure (layout, theme, i18n,
> routes, role preparation) but no content, chat or auth yet; see
> [frontend/README.md](frontend/README.md).

## Tech stack

- **Python 3.11+**, **FastAPI**, **Pydantic v2**
- **SQLAlchemy 2 (async)** + **asyncpg**, **Alembic** migrations
- **PostgreSQL 17** (Docker Compose)
- **httpx** for the async Gmail client (OAuth 2.0 with automatic token refresh),
  **tenacity** for retries of transient API failures
- **Claude Agent SDK** for the AI agents (in-process MCP tools, structured output)
- **structlog** for structured logging
- **pytest** + **pytest-asyncio**, **ruff**, **mypy**, managed with **uv**
- Frontend: **pnpm** workspaces + **Turborepo**, **Vite** + **React** +
  **TypeScript**, **Tailwind CSS** + **shadcn/ui**, **React Router**,
  **TanStack Query**, **Zustand**, **i18next**, **Vitest** + **Testing Library**

## Project structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/                  # FastAPI app + lifespan (main.py), shared deps, error handlers, /api/v1 router
│   │   ├── core/                 # settings, structured logging (structlog), base domain exceptions
│   │   ├── db/                   # declarative base, async engine/session factory, generic repository
│   │   ├── integrations/
│   │   │   ├── claude_agent/     # Claude Agent SDK connection, per-user sessions, agent run tracing
│   │   │   └── gmail/            # OAuth token manager, async Gmail client (retries), authorize script
│   │   ├── modules/
│   │   │   ├── emails/           # models, schemas, repository, service, router
│   │   │   ├── email_processing/ # plain text, keyword rules/classifier, triage agent, tools, Gmail actions
│   │   │   └── auth/             # work in progress
│   │   ├── worker/               # work in progress
│   │   ├── alembic/              # migrations
│   │   └── test/
│   │       ├── unit/             # no infrastructure: fakes for Gmail and the agent
│   │       └── integration/      # real PostgreSQL (separate _test database)
│   ├── .env.example
│   ├── docker-compose.yml        # API + PostgreSQL
│   ├── Dockerfile
│   └── pyproject.toml
├── frontend/                     # pnpm + Turborepo monorepo (see frontend/README.md)
│   ├── apps/
│   │   └── web/                  # Vite + React web app: layout, theme, i18n, routes, pages
│   ├── packages/
│   │   ├── core/                 # shared logic without UI: roles, section registry, i18n, chat contracts
│   │   ├── tokens/               # design tokens shared by web and mobile (no dependencies)
│   │   ├── api-client/           # API types and client generated from the backend OpenAPI schema
│   │   └── config/               # shared TypeScript, ESLint and Prettier config
│   ├── docker-compose.yml        # web dev server
│   └── Dockerfile
├── docker-compose.yml            # whole stack: includes backend/ and frontend/ compose files
├── prompts/                      # prompts used to build the project (EN and ES)
├── CLAUDE.md                     # development guidelines for Claude Code
├── data/                         # created at runtime: Claude agent config, workspaces, sessions (git-ignored)
├── logs/                         # created at runtime: agents.jsonl (git-ignored)
└── secrets/                      # Google OAuth files (git-ignored)
```

Each module follows the same layering: **router → service → repository → model**.
Dependencies are injected with `Annotated[..., Depends(...)]`; a single session
factory, Gmail client and Claude agent client are created in the app lifespan
and shared. Business errors are domain exceptions translated to HTTP responses
in `app/api/errors.py` (404, 409, 502).

### Email triage

`app/modules/email_processing/triage.py` files incoming emails in three steps:

1. **Keyword rules** classify what they can; the matching label is applied directly.
2. The rest go to the **classification agent**, which reads the email through
   read-only tools and returns a structured decision: category, action
   (keep / archive / spam / trash), mark as read, confidence and reasoning.
3. The decision is applied on Gmail in a single call. Low-confidence or invalid
   decisions only get the `Assistant/Review` label; "trash" means the
   `Assistant/Trash` label, so nothing is deleted without the user.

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

Whole stack (API, database and web dev server) from the repository root:

```bash
docker compose up --build -d
docker compose exec api uv run --no-sync alembic upgrade head
```

Backend only: run the same commands from `backend/`. Both files use the
Compose project `personal-ai`, so use one entry point at a time.

- Web: <http://localhost:5173>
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

## Frontend

```bash
cd frontend
pnpm install     # Node.js 24+, pnpm 12
pnpm dev         # http://localhost:5173
pnpm check       # lint + typecheck + tests
```

Details (architecture, commands, Docker) in [frontend/README.md](frontend/README.md).

### Connecting the web to the API

| Variable | Where | Default | Purpose |
| --- | --- | --- | --- |
| `CORS_ORIGINS` | `backend/.env` (JSON list) | `["http://localhost:5173","http://127.0.0.1:5173"]` | Browser origins allowed to call the API. Explicit origins only: `*` is rejected. |
| `VITE_API_URL` | `frontend/apps/web/.env.development`, or the environment | `http://localhost:8000` | API base URL used by the web. Public: it is embedded in the bundle, never put secrets in `VITE_*`. |

In Docker, `VITE_API_URL` is still `http://localhost:8000`: the browser, not
the container, calls the API.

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

### Logs

Logs are structured (structlog) and go to stdout: readable in development,
JSON in Docker (`LOG_FORMAT=console|json`, `LOG_LEVEL`). Agent activity
(`channel=agent`) is also written to `logs/agents.jsonl` at the repository root
(rotating; mounted from the container). Every agent execution has a `run_id`
that ties together its tool calls, result and the actions applied:

```bash
docker compose logs -f api                       # everything
grep '"run_id": "<id>"' ../logs/agents.jsonl     # one agent execution
```

Secrets (tokens, API keys) are redacted and email bodies are never logged.

### Tests

Integration tests need the database container running (`docker compose up -d db`).
They use a separate database (`<POSTGRES_DB>_test`, created automatically) and
never touch your real data; Gmail is replaced by an in-memory fake.

New migration after changing models (on the host, with the `DATABASE_URL`
override from [Running on the host](#running-on-the-host-optional)):

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```
