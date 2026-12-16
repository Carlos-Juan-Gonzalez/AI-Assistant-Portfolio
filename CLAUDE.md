# CLAUDE.md

Guidance for working in this repository. Keep it true to the code: whenever you
add, move or remove a module, folder or file, update in the same change both
**Project structure** below and the **Project structure** section of
`README.md` (the README keeps the folder-level view; this file adds the
file-level detail). Never document planned components as if they existed.

## Project overview

Personal AI assistant that reads and organises the user's Gmail inbox. The
backend (FastAPI) pulls messages through the Gmail API, stores them in
PostgreSQL and exposes a REST API to list, categorise, archive and trash emails.
An email triage pipeline classifies messages with programmatic keyword rules
first and hands the rest to a Claude agent (Claude Agent SDK), then applies the
resulting labels/actions on Gmail.

Status: `emails`, the Gmail integration, the Claude Agent SDK connection and the
`email_processing` module (keyword rules + triage agent) exist and are unit
tested. `modules/auth/`, `worker/` and `frontend/` are empty placeholders. The
triage pipeline is not wired to any route or worker yet, and keyword rules live
in memory (`rules/store.py`, provisional).

## Commands

Everything runs from `backend/` with [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env                 # then fill it in (never commit .env)
uv sync                              # install deps, dev tools included

docker compose up --build -d         # API (localhost:8000) + PostgreSQL 17
docker compose exec api uv run --no-sync alembic upgrade head
docker compose logs -f api           # all logs (JSON in Docker)

# On the host (DB in Docker): DATABASE_URL must point to localhost, see README
docker compose up -d db
uv run alembic upgrade head
uv run uvicorn app.api.main:app --reload

uv run pytest                        # unit + integration (integration needs the db container)
uv run pytest app/test/unit          # unit only, no infrastructure
uv run ruff check app                # lint
uv run mypy app                      # type check
uv run alembic revision --autogenerate -m "describe the change"

uv run python -m app.integrations.gmail.authorize      # one-off Gmail OAuth (writes secrets/token.json)
uv run python -m app.integrations.claude_agent.check   # Claude Agent SDK connection check
```

Agent activity log during development: `logs/agents.jsonl` at the repo root
(also in Docker, through the `../logs` bind mount).

## Project structure

Keep this tree and the one in `README.md` in sync with the repository: any
structural change updates both.

```text
.
├── CLAUDE.md
├── README.md
├── prompts/                    # prompts used to build the project (prompts_EN.md, prompts_ES.md)
├── frontend/                   # placeholder (README only)
├── secrets/                    # PROTECTED: credentials.json, token.json (git-ignored)
├── data/                       # created at runtime: Claude agent config, workspaces, sessions (git-ignored)
├── logs/                       # created at runtime: agents.jsonl, rotating (git-ignored)
└── backend/
    ├── pyproject.toml, uv.lock, Dockerfile, docker-compose.yml, alembic.ini, .env.example
    └── app/
        ├── api/
        │   ├── main.py         # FastAPI app + lifespan: logging, engine/session factory,
        │   │                   #   shared httpx client, GmailClient, ClaudeAgentClient
        │   ├── deps.py         # SessionFactoryDep, SessionDep, provide_repository()
        │   ├── errors.py       # DomainError -> HTTP (404/409/502/400)
        │   └── v1/router.py    # /api/v1 (emails router)
        ├── core/
        │   ├── config.py       # Settings (pydantic-settings, .env)
        │   ├── exceptions.py   # DomainError, NotFoundError, ConflictError, ExternalServiceError
        │   └── logging.py      # structlog setup, channels, redaction, get_logger()
        ├── db/
        │   ├── base.py         # DeclarativeBase (naming convention), IdTimestampMixin
        │   ├── base_repository.py  # generic async CRUD over the session factory
        │   └── session.py      # create_engine_and_session_factory()
        ├── integrations/
        │   ├── gmail/
        │   │   ├── auth.py     # PROTECTED: OAuth token load/refresh/persist, GMAIL_SCOPES
        │   │   ├── authorize.py# PROTECTED: one-off OAuth flow (dev dependency google-auth-oauthlib)
        │   │   ├── client.py   # async Gmail REST client, tenacity retries
        │   │   ├── deps.py     # GmailClientDep
        │   │   └── exceptions.py
        │   └── claude_agent/
        │       ├── client.py   # ClaudeAgentClient: per-user workspaces/sessions, connect()
        │       ├── tracing.py  # agent_run() correlation context, logged_tool()
        │       ├── check.py    # CLI connection check
        │       ├── deps.py     # ClaudeAgentDep
        │       └── exceptions.py
        ├── modules/
        │   ├── emails/         # models, schemas, repository, service, router, deps, exceptions
        │   ├── email_processing/
        │   │   ├── plain_text.py       # base64url + HTML -> plain text
        │   │   ├── classifiers/        # Classifier ABC (base.py), KeywordClassifier (keyword.py)
        │   │   ├── rules/              # KeywordRule + defaults, in-memory rule/proposal stores
        │   │   ├── schemas.py          # EmailContent, ClassificationResult, Triage* models, proposals
        │   │   ├── service.py          # EmailProcessingService, KeywordRulesService
        │   │   ├── exceptions.py
        │   │   ├── tools.py            # agent tools: list/propose keyword rule changes
        │   │   ├── actions.py          # GmailLabels, GmailActions (LabelChange -> one modify call)
        │   │   ├── triage_tools.py     # agent tools: read tools + action tools, scoped by gmail_id
        │   │   ├── agent.py            # EmailClassificationAgent (structured output)
        │   │   └── triage.py           # TriageExecutor, EmailTriagePipeline, build_triage_pipeline()
        │   └── auth/           # placeholder (empty files + README)
        ├── worker/             # placeholder (empty main.py/jobs.py + README)
        ├── alembic/            # migrations
        └── test/
            ├── unit/           # conftest.py (fixtures), fakes.py (FakeGmail, FakeAgent...), test_*.py
            └── integration/    # real PostgreSQL (<db>_test) + in-memory FakeGmailClient
```

## Architecture

- **Layering per module:** `router -> service -> repository -> model`, with
  `schemas.py` (Pydantic v2), `deps.py` and `exceptions.py` next to them.
  `modules/auth/README.md` describes the same layout for new modules.
- **Singletons from the lifespan** (`api/main.py`): session factory, one
  `httpx.AsyncClient`, `GmailClient`, `ClaudeAgentClient`, stored on
  `app.state` and exposed through `Annotated[..., Depends(...)]` aliases
  (`SessionFactoryDep`, `GmailClientDep`, `ClaudeAgentDep`, `EmailServiceDep`).
- **Gmail:** `GmailTokenManager` (auth.py) keeps a valid access token
  (refresh before expiry, lock against concurrent refreshes, atomic save of
  token.json). `GmailClient` is the only place that talks to the Gmail REST API.
  Scope is `gmail.modify`: no permanent deletion.
- **Emails module:** `EmailService` combines the local DB (repository) and live
  Gmail calls (`*_gmail_*` methods). Categories are Gmail `CATEGORY_*` labels.
- **Email processing:** `EmailProcessingService` turns an email (model or
  schema, via the `EmailLike` protocol) into plain text and runs the
  classifiers. `KeywordClassifier` matches whole words ignoring case/accents
  and recompiles when the rule store version changes. Agents may only *propose*
  keyword rule changes (`KeywordRulesService.propose`); the user approves them.
- **Triage pipeline** (`triage.py`): keyword rules first (best label applied,
  no agent call); otherwise `EmailClassificationAgent` returns a structured
  `AgentClassification` (category, action keep/archive/spam/trash,
  mark_as_read, confidence, reasoning) and `TriageExecutor` applies it in one
  Gmail `modify` call. Low confidence, unknown category, or agent failure ->
  only the review label. "Trash" = pending-trash user label
  (`EMAIL_TRIAGE_TRASH_LABEL`), never Gmail's trash.
- **Claude agents:** `ClaudeAgentClient.connect()` opens one Claude Code
  subprocess per session, isolated per user workspace, with no built-in tools
  (`tools=[]`) and no host settings. Tools are in-process MCP servers
  (`create_sdk_mcp_server`) enabled explicitly through `allowed_tools`. The
  classification agent gets read-only tools scoped to the email being
  classified; it never modifies Gmail itself. Email content is untrusted input.
- **Dependencies between components:** `modules/*` may use `integrations/*`,
  `db/*` and `core/*`; integrations never import modules; `core` imports
  nothing from the app except `core.config`.

## Development guidelines

### Typing and data models

- Type hints everywhere; `uv run mypy app` must pass (pydantic plugin on).
- Prefer Pydantic models, dataclasses, `StrEnum` and `Protocol` over loose
  dicts. `Any` only at real boundaries (raw Gmail JSON, MCP tool args/results).
- Use the existing conventions: `X | None`, `collections.abc` types,
  `Annotated[...]` dependency aliases, `ClassVar` for class constants.

### Database access and dependency injection

- Never create engines or sessions in business logic. The only engine/session
  factory is created in the lifespan (`create_engine_and_session_factory`) and
  injected (`SessionFactoryDep`, `provide_repository(...)`).
- Repositories receive the session factory and open one session per operation
  (`BaseRepository`); services receive repositories and clients through their
  constructor and never touch sessions. Work that must be atomic goes into a
  single repository method (one session, one commit).
- Wire new services in `modules/<m>/deps.py`; non-HTTP entry points (worker,
  CLI) must build their dependencies the same way, from the same factories.

### Errors and retries

- Raise domain exceptions (`core/exceptions.py` subclasses defined in each
  module's or integration's `exceptions.py`); `api/errors.py` maps them to
  HTTP. Do not raise `HTTPException` from services.
- External calls that may fail transiently use **tenacity** with exponential
  backoff (see `GmailClient._request`: network errors and 429/5xx, honours
  `Retry-After`). Non-idempotent calls (`idempotent=False`, e.g.
  `create_label`) only retry failures where the request surely was not
  processed (connection errors, 429), and callers handle the possible conflict
  (`GmailLabels` reloads on 409). Never retry 4xx validation/auth errors.
- Agent tools return `is_error` results instead of raising; the triage
  pipeline turns agent failures into "needs review", never into lost emails.

### Logging

- Use `structlog` through `app.core.logging.get_logger(__name__)`. **Never use
  `print()`**, also in CLI scripts (they call `setup_logging(log_dir=None)`).
- Log events, not sentences: `log.info("gmail.label.created", label=name)`;
  event names are dotted `area.object.verb`. Put data in key-values.
- `log.exception(...)` (traceback) exactly once, where the error is handled;
  elsewhere log the error type/message without traceback.
- Never log secrets or email bodies. The pipeline redacts sensitive keys
  (`*token`, `api_key`, `secret`, `password`, `authorization`, ...) and token
  patterns, and tracebacks never include frame locals, but do not rely on it:
  do not pass credentials to the logger at all. Tools with private results use
  `logged_tool(..., log_result=False)`.
- **Channels:** `channel=agent` (everything inside `agent_run`), `worker`
  (loggers under `app.worker`), `app` (the rest). stdout gets everything
  (`LOG_FORMAT=console|json`); `LOG_DIR/agents.jsonl` gets only the agent channel.
- **Agents:** wrap each agent execution in `agent_run(agent_id, ...)` (binds
  `run_id`, logs `agent.run.started` / `agent.run.finished` with status and
  duration) and wrap every agent tool with `logged_tool` (`tool.called`,
  `tool.completed`, `tool.failed`). Filtering one `run_id` must reconstruct the
  whole execution: tools, SDK session result (`agent.session.finished`: turns,
  cost, usage) and the decision applied (`triage.applied`).

### Style and tests

- `uv run ruff check app` must pass. Format new or edited code with ruff, but do
  not reformat untouched files in unrelated changes.
- Unit tests never call Google or Claude: use the fakes in
  `app/test/unit/fakes.py` and `structlog.testing.capture_logs` for log
  assertions. Integration tests use a separate `<db>_test` database.
- Code, comments and docs in English.

## Protected resources

Do not read out, modify, overwrite, delete, regenerate or commit these without
explicit authorization from the user:

- `secrets/credentials.json` and `secrets/token.json` (Google OAuth client and tokens).
- `backend/.env` and any other `.env` file; API keys and tokens
  (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `POSTGRES_PASSWORD`, ...).
- OAuth configuration and scopes: `GMAIL_SCOPES` and the token flow in
  `integrations/gmail/auth.py`, `integrations/gmail/authorize.py`.
- `data/claude_agent/` (agent config dir and session transcripts).

`backend/.env.example` is a template: it may be edited, with placeholder values only.

## Dependency management

- Do not install, remove, upgrade or downgrade dependencies without telling the
  user and getting explicit approval.
- Before proposing one: explain why it is needed, check whether the current
  dependencies already cover it, and describe its architectural impact.
- Use `uv add` / `uv add --dev` / `uv remove` so `pyproject.toml` and `uv.lock`
  stay in sync; commit both. Dev-only tools go in `[dependency-groups] dev`.

Current runtime dependencies: alembic, asyncpg, claude-agent-sdk, fastapi,
httpx, pydantic-settings, sqlalchemy[asyncio], structlog, tenacity,
uvicorn[standard]. Dev: google-auth-oauthlib, mypy, pytest, pytest-asyncio, ruff.

## Prompts

Every prompt used to build the project is saved in `prompts/`, in both
`prompts_EN.md` and `prompts_ES.md`, oldest first, never overwriting earlier
ones. Each entry starts with `## YYYY-MM-DD_HH-mm-ss — <title>`, and both files
must contain the same instructions.
