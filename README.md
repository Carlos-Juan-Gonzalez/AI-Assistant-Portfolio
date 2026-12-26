# Personal AI Assistant

Portfolio and personal assistant. The backend reads and organises your Gmail
inbox: it pulls messages through the Gmail API, stores them in PostgreSQL and
exposes a REST API to list, categorise, archive and trash emails. The frontend
is a monorepo for the web client (and, later, desktop and mobile clients).

> **Status:** work in progress. The emails module, the Gmail integration and
> the Claude Agent SDK connection are implemented and tested. **Keyword triage
> can be run**: keyword rules live in PostgreSQL and are managed through the
> API, runs are dry runs by default (Gmail is only read) and every result is
> stored in a history you can query or review on a development page. The
> **classification agent** (Claude Haiku 5.5) is connected behind its own
> switches, off by default: emails that no rule matches go through a prompt
> injection guardrail and then to the agent, which files them or leaves you a
> **pending decision** to answer through the API. A
> background **worker** triages the new emails periodically and, once enabled,
> leaves the inbox empty. `auth` is a placeholder. The web frontend has its structure (layout, theme,
> i18n, routes, role preparation) but no content, chat or auth yet; see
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
│   │   │   ├── email_processing/ # keyword rules (DB) + classifier, triage plan/apply, run use case,
│   │   │   │                     #   triage_results history, API routers, dev page, guardrails, agent, pending decisions
│   │   │   └── auth/             # work in progress
│   │   ├── worker/               # triage worker: loop (main.py), jobs, state, manual command (run_triage.py)
│   │   ├── alembic/              # migrations
│   │   └── test/
│   │       ├── unit/             # no infrastructure: fakes for Gmail and the agent
│   │       └── integration/      # real PostgreSQL (separate _test databases), migrations included
│   ├── .env.example
│   ├── docker-compose.yml        # API + worker + PostgreSQL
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
├── logs/                         # created at runtime: agents*.jsonl (git-ignored)
└── secrets/                      # Google OAuth files (git-ignored)
```

Each module follows the same layering: **router → service → repository → model**.
Dependencies are injected with `Annotated[..., Depends(...)]`; a single session
factory, Gmail client and Claude agent client are created in the app lifespan
and shared. Business errors are domain exceptions translated to HTTP responses
in `app/api/errors.py` (404, 409, 502).

### Email triage

`app/modules/email_processing/` files incoming emails:

```text
keyword rules ──match──────────────────────────────► label + archive
     │ no match
     ├─ agent disabled (default) ──────────────────► review label
     ▼
guardrail ──suspicious─────────────────────────────► quarantine label (the agent never sees it)
     ▼
agent (Claude Haiku 5.5) ──sure────────────────────► label + archive
     └─ not sure, or it needs your approval ───────► review label + pending decision
```

1. **Keyword rules in PostgreSQL** (`keyword_rule_groups`,
   `keyword_rule_signals`), managed through `/api/v1/keyword-rules`. A group
   has a label (unique ignoring case, like Gmail labels), a priority (lower
   numbers go first), an active/inactive flag and a list of **signals**:
   - type `text` (whole word or phrase in the subject or body, ignoring case
     and accents) or `sender` (`a@b.com` is that exact address; `b.com` is the
     domain and its subdomains). Senders are compared with the real address of
     the `From` header, never the display name.
   - strength `strong` or `weak`. A group matches with one strong signal
     anywhere, one weak text in the subject, or two distinct weak signals (a
     weak sender counts as one).

   The database rejects the same signal twice in a group (409). An empty group
   always stays inactive, and an active one must be able to match (weak
   senders alone cannot). The migration `c5d81f0a6b27` **deletes every earlier
   rule** and loads seven groups, in this order: `Seguridad`,
   `Trabajo/Procesos` (applications, next rounds and rejections),
   `Trabajo/Ofertas`, `Facturas` (also subscriptions and renewals), `Compras`,
   `Citas` and `Desarrollo`. Its downgrade restores the old schema without any
   rules: the deleted ones cannot be recovered.
2. **One snapshot per run.** A run loads the active rules once and classifies
   every email with them; rule changes during a run apply to the next one.
3. **First group by priority.** If several groups match, the first by priority
   is the decision, however many signals the others have. No match → the email
   goes to the agent or, while it is disabled, to review (`Assistant/Review`
   label, `needs_review` with source `none`).
   **Every triaged email leaves the inbox**, labelled and archived in the same
   call and never marked as read; one that fails stays there.
4. **Plan, then apply.** Every decision becomes a plan (labels to add and
   remove, labels that would have to be created) computed by reading Gmail
   only. Only real runs build the component that writes it to Gmail (one
   `modify` call, creating missing labels).
5. **Dry run by default, with one switch per origin.** While
   `EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS=false` (the default) nothing the rules
   decide is written, whatever the request says;
   `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS` does the same for the agent, the
   quarantine and your answers. So the rules can work for real while the agent
   is still being tested. With a switch at `true`, that origin applies its
   changes unless the request asks for `dry_run` (the API, the dev page and
   the command default to a dry run). `dry_run_forced` tells that a real run
   was asked and no switch allowed it. The Gmail writer is never built for the
   part in dry run, and everything else gets a read-only Gmail adapter.
6. **History (`triage_results`)**: one row per email and run, with the email
   (id, thread, sender, subject, date), decision source (`keyword`, `agent`,
   `guardrail`, `user`, `none`), status (`applied`, `dry_run`, `needs_review`,
   `quarantined`, `failed`), group, matched signals and where they were found
   (sender, subject or body), score, action, confidence, reasoning,
   the labels added/removed (or that would be, in a dry run), labels to create,
   `guardrail_signals`, `batch_id`, `run_id` (agent runs) and error.
7. **Processed emails.** An email that already has a real `applied`,
   `needs_review` or `quarantined` result is skipped by later runs; dry runs block nothing,
   so a test can be repeated after changing the rules. `reprocess` includes them again. `limit` is the maximum number of emails
   **processed**: skipped emails do not count, and references keep being read
   until `limit` emails are processed or Gmail has no more.
8. **One real run at a time**, whoever starts it (worker, API or console): a
   PostgreSQL advisory lock. The API answers 409 if it is taken.

"Trash" always means the `Assistant/Trash` label, so nothing is deleted
without you.

### Guardrail, agent and pending decisions

**Guardrail.** Emails are untrusted input. Before the agent sees one, a
deterministic detector (no LLM) looks for prompt injection in Spanish and
English: instructions to an AI, chat or role markers, mentions of the agent or
its tools, attempts to dictate the result and long encoded blocks, also in the
subject, names, headers, quoted text and hidden text. A suspicious email gets the `Assistant/Quarantine` label and never
reaches the agent. It prefers false positives, but hidden text (`display:none`, invisible
characters...) is not a reason on its own, since most newsletters have some:
the agent simply never gets it, only what you would see. More checks can be added through the
`Guardrail` interface.

**Agent.** It reads one email, with read-only tools limited to it, and returns a
structured output; the code applies it. It never writes to Gmail. It may choose
the labels of your active rules plus `EMAIL_TRIAGE_AGENT_EXTRA_CATEGORIES`. At
most `EMAIL_TRIAGE_MAX_AGENT_CALLS_PER_RUN` emails per run are sent to it; the
rest go to review.

**Pending decisions.** The agent works unattended, so it never waits: it leaves
a question and the run goes on. Reasons: `uncertain`, `low_confidence`,
`unknown_category`, `manipulation_suspected` (the email tries to influence the
agent) and `approval_required` (by default `spam` and `trash` are only
proposed). Meanwhile the email has the review label.

**If Claude is not available** (credentials, usage limit, overload, timeout,
network), the rules and the guardrail go on, the agent is not called again in
that run and its emails stay in the inbox for the next one without spending
attempts. `POST /triage/run` (`agent.unavailable`, `unavailable_cause`,
`left_in_inbox`) and the dev page say so, and the worker keeps the reason in
`worker_state` (`last_failure_reason`, `last_failure_cause`, `last_failure_at`).
A failure of a single email does spend an attempt.

#### Try the agent in dry run

1. Configure Claude ([Set up Claude](#3-set-up-claude-agent-sdk)), run
   `alembic upgrade head` and set in `backend/.env`:

   ```bash
   EMAIL_TRIAGE_AGENT_ENABLED=true
   EMAIL_TRIAGE_APPLY_AGENT_ACTIONS=false
   ```

2. Launch a run and look at the results (source `agent` or `guardrail`):

   ```bash
   uv run python -m app.worker.run_triage --limit 5
   ```

   The emails sent to the agent use your Claude plan or API credit, also in dry
   run. Session transcripts, which contain those emails, are kept in the agent
   data directory (`CLAUDE_AGENT_DATA_DIR`; in Docker, one volume for the API and
   another one for the worker).
3. When you trust it, set `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS=true`. The next
   worker pass files the emails it had only tested.

#### Review quarantine and pending decisions from Swagger

Open <http://localhost:8000/docs>, section **triage**:

- **Quarantine:** `GET /api/v1/triage/results` with `status=quarantined`.
  `guardrail_signals` says what fired and where. In Gmail, look at the
  `Assistant/Quarantine` label; to file an email, change its labels there.
- **Pending decisions:** `GET /api/v1/triage/decisions` with `status=pending`:
  each one has the question, the reason, the suggestions and the `gmail_id`,
  sender and subject to find the email.
- **Answer one:** `POST /api/v1/triage/decisions/{decision_id}/resolve`:

  ```json
  {"category": "Personal", "action": "keep", "mark_as_read": false}
  ```

  `keep` and `archive` need a category: the label of a rule group, an extra
  category or one of your Gmail labels. `{"action": "spam"}` and
  `{"action": "trash"}` do not. The label is applied, the review label removed
  and a result with source `user` stored. With
  `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS=false` the answer is stored
  (`resolution_dry_run: true`) but Gmail does not change.
- A decision is answered once (409 afterwards). If you moved the email in Gmail
  the answer is 409, and 404 if it no longer exists; it stays pending.
  `superseded` means that a later run filed the same email.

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
| GET | `/api/v1/keyword-rules` | List keyword groups with their signals, in priority order (`active`) |
| POST | `/api/v1/keyword-rules` | Create a group (`label`, `priority`, `is_active`, `signals`: `type`, `strength`, `value`) |
| GET | `/api/v1/keyword-rules/{group_id}` | Get a group |
| PATCH | `/api/v1/keyword-rules/{group_id}` | Edit label, priority or active flag |
| DELETE | `/api/v1/keyword-rules/{group_id}` | Delete a group |
| POST | `/api/v1/keyword-rules/{group_id}/signals` | Add signals (all or nothing; duplicates → 409) |
| DELETE | `/api/v1/keyword-rules/{group_id}/signals/{signal_id}` | Remove a signal (the last one deactivates the group) |
| POST | `/api/v1/triage/run` | Triage run (`limit`, `query`, `labels`, `dry_run`, `reprocess`): summary + results |
| GET | `/api/v1/triage/results` | Triage history (`status`, `source`, `category`, `dry_run`, `batch_id`, `gmail_id`, `date_from`, `date_to`, `offset`, `limit`) |
| GET | `/api/v1/triage/results/{id}` | One triage result |
| GET | `/api/v1/triage/decisions` | Questions the agent left for you (`status`, `offset`, `limit`) |
| GET | `/api/v1/triage/decisions/{decision_id}` | One pending decision |
| POST | `/api/v1/triage/decisions/{decision_id}/resolve` | Answer it (`category`, `action`, `mark_as_read`) |

Errors: 404 (missing group, signal, result or decision), 409 (duplicate label or
signal, decision already closed or its email moved), 422 (invalid request), 400 (domain rule: reserved label, active
group that could never match, unknown category), 502 (Gmail failed).

Example:

```bash
curl "http://localhost:8000/api/v1/emails/gmail/messages?limit=5&query=is:unread"

# Dry triage run over the 20 latest inbox emails, then the results
curl -X POST http://localhost:8000/api/v1/triage/run \
     -H "Content-Type: application/json" -d '{"limit": 20}'
curl "http://localhost:8000/api/v1/triage/results?status=dry_run&limit=20"
```

The run summary counts: `examined` (references read from Gmail),
`processed` (emails with a result), `skipped` (already applied, or
no longer in the inbox; not stored), `matched` (by a rule), `no_match` (sent to
review without agent) and `failed`. `agent` has the numbers of the agent:
`calls`, `classified`, `pending_decisions`, `quarantined`, `over_limit` and
whether Claude was available.

### Triage: development page and command

- **`GET /dev/triage`** (only with `APP_ENV=development`; the route does not
  exist in other environments and is not in the OpenAPI schema): latest
  results with basic filters (status, source, group, dry run, batch), a link
  to each email in Gmail, the current keyword groups, and a button that
  launches a **dry** run with a configurable number of emails. Email content
  is escaped (untrusted input). Open <http://localhost:8000/dev/triage>.
- **Command** for a manual run:

  ```bash
  cd backend
  uv run python -m app.worker.run_triage --limit 20                    # dry run
  uv run python -m app.worker.run_triage --query "newer_than:7d" --label INBOX
  uv run python -m app.worker.run_triage --reprocess                   # include applied emails
  uv run python -m app.worker.run_triage --apply                       # real run, only if
                                                                        # the switch of each origin allows it
  docker compose exec api uv run --no-sync python -m app.worker.run_triage --limit 20
  ```

| Variable | Default | Purpose |
| --- | --- | --- |
| `EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS` | `false` | `false`: what the rules decide is only planned. `true`: it is applied unless the run asks for `dry_run`. |
| `EMAIL_TRIAGE_AGENT_ENABLED` | `false` | Send the emails no rule matches to the guardrail and the agent. |
| `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS` | `false` | The same switch for the agent, the quarantine and your answers. |
| `EMAIL_TRIAGE_AGENT_MODEL` | `claude-haiku-5-5` | Model of the triage agent, independent of `CLAUDE_AGENT_MODEL`. |
| `EMAIL_TRIAGE_AGENT_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh` or `max`. |
| `EMAIL_TRIAGE_AGENT_TIMEOUT_SECONDS` | `45` | Time per email; a timeout counts as Claude not available. |
| `EMAIL_TRIAGE_MAX_AGENT_CALLS_PER_RUN` | `50` | Emails sent to the agent per run; the rest go to review. |
| `EMAIL_TRIAGE_AGENT_EXTRA_CATEGORIES` | `["Personal","Newsletters"]` | Categories besides the labels of the rules (JSON list). |
| `EMAIL_TRIAGE_ACTIONS_REQUIRING_APPROVAL` | `["spam","trash"]` | Actions the agent can only propose (JSON list). |
| `EMAIL_TRIAGE_MIN_CONFIDENCE` | `0.7` | Below it, the agent's decision becomes a question. |
| `EMAIL_TRIAGE_QUARANTINE_LABEL` | `Assistant/Quarantine` | Label of the emails the guardrail stops. |
| `APP_ENV` | `development` | The dev page exists only with `development`. |

### Triage worker

`python -m app.worker.main` (Compose service `worker`) triages the new emails of
the inbox every 15 minutes. It does not run migrations: run
`alembic upgrade head` first.

```bash
cd backend
uv run python -m app.worker.main --once     # a single pass; exit code 1 if it fails
uv run python -m app.worker.main            # loop
docker compose logs -f worker               # with Docker Compose
```

- The **first pass covers the whole inbox**; the next ones, what arrived since
  the start of the last successful pass (`worker_state` table). Dry and real
  passes keep separate states, so you can review a dry pass over the whole
  inbox before enabling real runs. **The first real pass files the whole inbox.**
- An email that fails is tried again in the next passes, up to a maximum; then
  it stays in the inbox with a warning in the logs. If Gmail is not available
  the pass fails and the next one starts from the same point. If Claude is not
  available, the rules finish their work and the next pass also starts from the
  same point.
- Emails you move back to the inbox by hand are left alone.
- If the Gmail authorisation expires, run the authorize command again: the
  worker picks it up in its next pass.

| Variable | Default | Purpose |
| --- | --- | --- |
| `WORKER_TRIAGE_INTERVAL_MINUTES` | `15` | Minutes between passes. |
| `EMAIL_TRIAGE_MAX_ATTEMPTS` | `3` | Times an email that keeps failing is tried. |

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
(`channel=agent`) is also written to `logs/` at the repository root (rotating;
mounted from the containers), one file per process: `agents.jsonl` (API),
`agents-worker.jsonl` (worker) and `agents-cli.jsonl` (`run_triage`). Every agent execution has a `run_id`
that ties together its tool calls, result and the actions applied:

```bash
docker compose logs -f api                       # everything
grep '"run_id": "<id>"' ../logs/agents*.jsonl    # one agent execution
jq -c 'select(.run_id == "<id>")' ../logs/agents*.jsonl                     # same, with jq
jq -c 'select(.run_id == "<id>") | {timestamp, event, tool, status}' ../logs/agents*.jsonl
```

Triage runs log `triage.run.started` / `triage.run.finished` (with `batch_id`,
dry or real mode and the totals) and `triage.result.saved` per email; rule
changes log `keyword_rules.*` (never the values of the signals). The guardrail
logs `triage.quarantined` with the signals that fired; the agent,
`agent.manipulation_suspected`, `triage.decision.created` / `.resolved`,
`triage.agent.limit_reached` and `triage.agent.unavailable` (cause and emails
left). The `run_id` to filter by is stored in `triage_results` and
`triage_decisions`; emails the agent never read have none.

Secrets (tokens, API keys) are redacted and email bodies are never logged.

### Tests

Integration tests need the database container running (`docker compose up -d db`).
They use separate databases (`<POSTGRES_DB>_test`, plus
`<POSTGRES_DB>_migrations_test` where the Alembic migrations are run),
created automatically, and never touch your real data; Gmail and Claude are
replaced by in-memory fakes, and the Gmail one records any write.

New migration after changing models (on the host, with the `DATABASE_URL`
override from [Running on the host](#running-on-the-host-optional)):

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```
