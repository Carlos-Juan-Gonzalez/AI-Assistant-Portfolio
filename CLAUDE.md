# CLAUDE.md

Guidance for working in this repository. Keep it true to the code: whenever you
add, move or remove a module, folder or file, update in the same change both
**Project structure** below and the **Project structure** section of
`README.md` (the README keeps the folder-level view; this file adds the
file-level detail). Never document planned components as if they existed.

## Project overview

Portfolio and personal AI assistant. The backend (FastAPI) reads and
organises the user's Gmail inbox: it pulls messages through the Gmail API, stores them in
PostgreSQL and exposes a REST API to list, categorise, archive and trash emails.
An email triage pipeline classifies messages with programmatic keyword rules
first; the rest go through a prompt-injection guardrail and then to a Claude
agent (Claude Agent SDK), which decides or leaves a question for the user. The
code then applies the resulting labels/actions on Gmail. The frontend is a pnpm + Turborepo
monorepo; the web app is the first client, later wrapped by a desktop app
(Tauri) and joined by a mobile app (Expo/React Native) on the same backend.

Status: `emails`, the Gmail integration, the Claude Agent SDK connection and the
`email_processing` module exist and are tested. Triage can be run
(API `POST /api/v1/triage/run`, the dev page, the `run_triage` command): rules
live in PostgreSQL and are managed through `/api/v1/keyword-rules`, runs are
dry runs by default and every result goes to the `triage_results` history.
The classification agent is connected behind `EMAIL_TRIAGE_AGENT_ENABLED`
(default `false`: unmatched emails go to review), with its own apply switch.
Its questions are stored in `triage_decisions` and answered through
`/api/v1/triage/decisions`. Keyword change proposals are kept in memory
(`rules/store.py`, provisional) and the classification agent does not make any.
The worker (`python -m app.worker.main`, Compose service `worker`) triages the
new emails of INBOX periodically and, in real runs, leaves it empty.
`modules/auth/` is an empty placeholder. The web frontend has its structure
only: layout (sidebar + content + empty chat slot), theme, i18n (ES/EN),
registry-driven routes with role preparation, empty pages, the mascot icon and
a generated API client. Not implemented: chat (only contracts), email views,
auth (roles are a client-side switch in development), Tauri and Expo.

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

# Triage (dry run unless --apply AND the switch of each origin: EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS,
# EMAIL_TRIAGE_APPLY_AGENT_ACTIONS). The agent runs only with EMAIL_TRIAGE_AGENT_ENABLED=true
uv run alembic upgrade head                            # rules (+ seed), triage_results, triage_decisions, worker_state
uv run python -m app.worker.run_triage --limit 20 [--query "newer_than:7d"] [--label INBOX] [--reprocess] [--apply]
docker compose exec api uv run --no-sync python -m app.worker.run_triage --limit 20

# Worker: whole INBOX the first time, then only what is new. Dry passes while the switches are false
uv run python -m app.worker.main [--once]              # loop, or a single pass (exit code 1 if it fails)
docker compose logs -f worker
# Dev page (APP_ENV=development only): http://localhost:8000/dev/triage
```

Frontend, from `frontend/` (Node.js 24+, pnpm 12):

```bash
pnpm install                         # all workspace packages
pnpm dev                             # Vite dev server, http://localhost:5173
pnpm build                           # apps/web/dist
pnpm lint | pnpm typecheck | pnpm test   # ESLint, tsc --noEmit, Vitest (every package, via turbo)
pnpm check                           # lint + typecheck + test
pnpm format                          # Prettier
pnpm api:generate                    # regenerate packages/api-client from the running API
pnpm --filter @personal-ai/api-client generate --file <openapi.json>   # ... from a schema file
pnpm --filter @personal-ai/core test # one package
```

Docker, from the repository root (`docker-compose.yml` includes
`backend/docker-compose.yml` and `frontend/docker-compose.yml`, project
`personal-ai`):

```bash
docker compose up --build -d         # api + db + web (Vite dev server, source mounted)
docker compose up --build -d --renew-anon-volumes web   # after frontend dependency changes
cd frontend && docker compose up --build -d             # web only
```

Agent activity log during development: `logs/agents.jsonl` at the repo root
(also in Docker, through the `../logs` bind mount). Each process has its own
file, since two must not rotate the same one: `agents.jsonl` (API),
`agents-worker.jsonl` (worker) and `agents-cli.jsonl` (`run_triage`). One agent
execution: `jq -c 'select(.run_id == "<id>")' logs/agents*.jsonl` (the `run_id`
is also stored in `triage_results` and `triage_decisions`; emails that never
reach the agent have none).

## Project structure

Keep this tree and the one in `README.md` in sync with the repository: any
structural change updates both.

```text
.
├── CLAUDE.md
├── README.md
├── docker-compose.yml          # whole stack: includes backend/ and frontend/ compose files
├── prompts/                    # prompts used to build the project (prompts_EN.md, prompts_ES.md)
├── frontend/                   # pnpm workspaces + Turborepo (README.md: frontend docs)
│   ├── package.json, pnpm-workspace.yaml, pnpm-lock.yaml, turbo.json, prettier.config.js
│   ├── Dockerfile, docker-compose.yml, .dockerignore   # web dev server (no production stage)
│   ├── apps/
│   │   └── web/                # Vite + React + TS, Tailwind CSS 4 + shadcn/ui
│   │       ├── index.html      # inline script: applies the saved theme before paint
│   │       ├── vite.config.ts  # dev server (SPA fallback, optional polling) + Vitest config
│   │       ├── .env.development  # VITE_API_URL (public values only)
│   │       ├── components.json # shadcn/ui config
│   │       └── src/
│   │           ├── main.tsx    # browser router from buildRoutes(), favicon, providers
│   │           ├── app/        # AppProviders (Query, i18n), routes.tsx (from the registry),
│   │           │               #   stores.ts (preferences in localStorage), theme.ts, i18n.ts
│   │           ├── layout/     # AppLayout (slots), AppSidebar, SettingsMenu, ChatSlot, sectionIcons
│   │           ├── routing/    # RequireRole
│   │           ├── pages/      # PageShell, one page per section, NotFound, Forbidden, sectionPages.ts
│   │           ├── components/ # Mascot.tsx, ui/ (shadcn: sidebar, sheet, dropdown-menu...)
│   │           ├── hooks/      # use-mobile (sidebar overlay breakpoint)
│   │           ├── theme/      # tokens-plugin.ts (tokens -> CSS variables + Tailwind theme)
│   │           ├── lib/        # api.ts (client instance), favicon.ts, utils.ts (cn)
│   │           └── test/       # setup.ts, media.ts, renderApp.tsx
│   └── packages/
│       ├── core/src/           # no UI, no DOM (shared with React Native)
│       │   ├── auth/           # Role, hasRole(), session store (useSession, useRole)
│       │   ├── sections/       # SECTIONS registry, navSections(), buildSectionPath()
│       │   ├── chat/           # contracts only: ChatTransport, ChatEvent, ChatAction, PresentationMode
│       │   ├── guide/          # GUIDE_ATTRIBUTE (data-guide)
│       │   ├── i18n/           # locales/es.json + en.json, createI18n(), pickLanguage()
│       │   ├── preferences/    # preferences store (injected storage), resolveTheme(), layoutSlotOrder()
│       │   └── mascot/         # mascot SVG geometry (export @personal-ai/core/mascot)
│       ├── tokens/src/         # design tokens (@personal-ai/tokens): plain data, no dependencies
│       ├── api-client/         # openapi.json + src/schema.ts (generated), src/index.ts, scripts/generate.mjs
│       └── config/             # tsconfig/{base,react,web}.json, eslint/{base,react}.js, prettier.js
├── secrets/                    # PROTECTED: credentials.json, token.json (git-ignored)
├── data/                       # created at runtime: Claude agent config, workspaces, sessions (git-ignored)
├── logs/                       # created at runtime: agents*.jsonl, one per process, rotating (git-ignored)
└── backend/
    ├── pyproject.toml, uv.lock, Dockerfile, docker-compose.yml (api + worker + db), alembic.ini, .env.example
    └── app/
        ├── api/
        │   ├── main.py         # create_app(config) + lifespan: logging, engine/session factory,
        │   │                   #   shared httpx client, GmailClient, ClaudeAgentClient;
        │   │                   #   /dev router only with APP_ENV=development
        │   ├── deps.py         # SettingsDep, SessionFactoryDep, SessionDep, provide_repository()
        │   ├── errors.py       # DomainError -> HTTP (404/409/502/400)
        │   └── v1/router.py    # /api/v1 (emails, keyword-rules, triage routers)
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
        │   │   ├── client.py   # async Gmail REST client (tenacity retries), GmailReader protocol,
        │   │   │               #   ReadOnlyGmail adapter, create_gmail_client()
        │   │   ├── deps.py     # GmailClientDep
        │   │   └── exceptions.py
        │   └── claude_agent/
        │       ├── client.py   # ClaudeAgentClient: per-user workspaces/sessions, connect();
        │       │               #   create_claude_agent_client()
        │       ├── failures.py # Claude not available, or only this request failed?
        │       ├── tracing.py  # agent_run() correlation context, logged_tool()
        │       ├── check.py    # CLI connection check
        │       ├── deps.py     # ClaudeAgentDep
        │       └── exceptions.py   # ClaudeAgentUnavailable + UnavailableCause
        ├── modules/
        │   ├── emails/         # models, schemas, repository, service, router, deps, exceptions
        │   ├── email_processing/
        │   │   ├── plain_text.py       # base64url + HTML -> plain text
        │   │   ├── normalization.py    # normalize_keyword(), normalize_sender(),
        │   │   │                       #   extract_sender_address(), sender_matches()
        │   │   ├── classifiers/        # Classifier ABC (base.py); keyword.py: KeywordClassifier
        │   │   │                       #   (signals, strong/weak, priority; from a snapshot)
        │   │   ├── rules/              # keyword_rules.py: KeywordRule (frozen snapshot), group
        │   │   │                       #   invariants, reserved labels; store.py: proposals (memory)
        │   │   ├── guardrails/         # base.py: Guardrail protocol; injection.py:
        │   │   │                       #   PromptInjectionGuardrail
        │   │   ├── visible_text.py     # what a person sees of an email: the text the agent gets
        │   │   ├── models.py           # KeywordRuleGroup, KeywordRuleSignal, TriageResult,
        │   │   │                       #   PendingDecision (triage_decisions)
        │   │   ├── repository.py       # KeywordRuleRepository, TriageResultRepository,
        │   │   │                       #   PendingDecisionRepository (claim() locks a decision)
        │   │   ├── results.py          # TriageOutcome -> rows of triage_results / triage_decisions
        │   │   ├── schemas.py          # EmailContent, Signal, classification, Triage*, API models
        │   │   ├── service.py          # EmailProcessingService, KeywordRulesService (DB + proposals)
        │   │   ├── exceptions.py
        │   │   ├── actions.py          # LabelChange; read-only GmailLabels, CategoryResolver,
        │   │   │                       #   LabelPlanner; GmailWriter (only writer); GmailActions
        │   │   ├── triage.py           # TriagePlanner, PlanApplier (Gmail / DryRun), TriageExecutor,
        │   │   │                       #   AgentPath, AgentUsage, EmailTriagePipeline,
        │   │   │                       #   build_triage_pipeline(), build_answer_executor()
        │   │   ├── run_mode.py         # RunMode, resolve_run_mode(): the mode of each origin
        │   │   ├── triage_service.py   # TriageService: run() (manual), run_inbox() (worker pass),
        │   │   │                       #   results
        │   │   ├── decision_service.py # DecisionService: list, get and resolve pending decisions
        │   │   ├── run_lock.py         # TriageRunLock: one real run at a time (advisory lock)
        │   │   ├── router.py           # /keyword-rules and /triage routers (decisions included)
        │   │   ├── deps.py             # build_*/get_* service wiring (API and worker)
        │   │   ├── dev_page.py         # GET /dev/triage HTML page (development only)
        │   │   ├── tools.py            # agent tools: list/propose keyword rule changes
        │   │   ├── triage_tools.py     # agent tools: read tools over one email (SingleEmail,
        │   │   │                       #   wrap_untrusted()); action tools (not used by triage)
        │   │   └── agent.py            # EmailClassificationAgent: prompt, output schema, one session
        │   └── auth/           # placeholder (empty files + README)
        ├── worker/             # main.py: loop (--once, signals); jobs.py: run_inbox_triage(),
        │                       #   run_email_triage(); state.py: WorkerState + repository;
        │                       #   run_triage.py: CLI for manual runs; README
        ├── alembic/            # migrations
        └── test/
            ├── conftest.py     # triage settings of the tests, whatever .env says
            ├── unit/           # conftest.py (fixtures), fakes.py (FakeGmail, WriteForbiddenGmail,
            │                   #   FakeAgent, FakeClaude, fake repositories...), test_*.py (test_guardrail.py,
            │                   #   test_classification_agent.py, test_agent_runs.py, test_triage_run.py;
            │                   #   test_rule_seed.py: the seeded rules on sample emails)
            └── integration/    # real PostgreSQL (<db>_test) + in-memory FakeGmailClient;
                                #   test_decisions.py: pending decisions and passes with the agent;
                                #   test_migrations.py runs Alembic on <db>_migrations_test
```

## Architecture

- **Layering per module:** `router -> service -> repository -> model`, with
  `schemas.py` (Pydantic v2), `deps.py` and `exceptions.py` next to them.
  `modules/auth/README.md` describes the same layout for new modules.
- **App factory:** `create_app(config)` in `api/main.py` (`app = create_app()`);
  tests build apps with other settings. Settings are injectable
  (`SettingsDep`, override `get_settings` in tests).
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
  classifiers. `KeywordClassifier` is built from a snapshot of rules, compiled
  once (no shared mutable store).
- **Rule signals:** a group has a priority and a list of signals, each with a
  type (`sender` or `text`: whole word or phrase, ignoring case/accents) and a
  strength. A group matches with one strong signal anywhere, one weak text in
  the subject, or two distinct weak signals (all the weak senders count as
  one). If several groups match, the lowest `priority` number wins, then the
  lowest id; never the number of matches.
- **Normalization** (`normalization.py`): `normalize_keyword()` is the single
  normalization of text: reuse it, never write a second one. Senders only go
  through `normalize_sender()` (lowercase, ASCII only): folding accents would
  let `línkedin.com` pass for `linkedin.com`. Always compare the address from
  `extract_sender_address()`, never the display name; do not use
  `email.utils.parseaddr` (some Python versions return the display name of
  `a@b.com <x@evil.example>`). An ambiguous header has no sender. `a@b.com`
  is exact; `b.com` accepts the domain and its subdomains.
- **Keyword rules in PostgreSQL** (`keyword_rule_groups`,
  `keyword_rule_signals`): label unique ignoring case (functional index on
  `lower(label)`, like Gmail), `priority`, `is_active`. Each signal stores its
  type, strength, the value as typed and `Signal.normalized`;
  `UNIQUE (group_id, type, normalized_value)` rejects duplicates and the
  repository turns the violation into `DuplicateSignal` (409). Invariants,
  checked by the repository on what it commits (one session, `FOR UPDATE`): an
  empty group is always inactive (removing the last signal deactivates it) and
  an active group must be able to match (a strong signal or a text; weak
  senders alone never do). Migration `c5d81f0a6b27` deletes every earlier rule
  and seeds the seven current groups; its downgrade leaves no rules. The
  repository is public: migrations, tests and docs may only contain senders of
  services, never of people, nor content of real emails. Agents may only
  *propose* changes (`KeywordRulesService.propose`, proposals in memory,
  provisional); `approve()` applies them to the database in one transaction.
- **Triage pipeline** (`triage.py`): keyword rules first (first group by
  priority). What no rule matches: without the agent, to review
  (`needs_review`, source `none`); with it, guardrails -> agent -> decision or
  question. `TriagePlanner` turns any decision into a `TriagePlan` reading
  Gmail only (labels to add/remove/create); a `PlanApplier` executes it:
  `GmailPlanApplier` (one `modify` call through `GmailWriter`, the only class
  that writes) or `DryRunApplier` (returns the plan). **Inbox policy:** every
  plan takes the email out of INBOX, always with a label and in the same
  `modify` call. It lives only in `TriagePlanner._file()`: `keep` and
  `archive` both mean "label and archive"; never add archive conditions
  elsewhere. If a label is not available the email fails and stays. "Trash" =
  pending-trash user label (`EMAIL_TRIAGE_TRASH_LABEL`), never Gmail's trash.
- **Guardrails** (`guardrails/`): only for emails that would go to the agent,
  before the call limit and also while Claude is down. `Guardrail` is a
  protocol (`inspect(email) -> signals`); `build_triage_pipeline()` lists the
  active ones, so another check needs no change in the pipeline. If one
  raises, the email fails (never "let it through").
  - `PromptInjectionGuardrail` is deterministic: instructions to an AI (ES/EN),
    chat/role markers, mentions of the tools or the agent, dictated output,
    and encoded blocks, over
    everything in the email (headers, names, quoted text, HTML), hidden text
    included.
  - It prefers false positives, but hidden text (HTML/CSS, invisible
    characters) on its own does not fire: most newsletters have it. Its signals
    are stored only next to another one.
  - In exchange, the agent never gets hidden text: `visible_text.py` drops it
    (judged on a phone and a desktop width; in doubt, dropped) and prefers the
    HTML part, as Gmail shows it. The guardrail and the keyword rules read
    everything. It is not a browser: some hidden text may get through.
  - Suspicious -> quarantine label, status `quarantined`, source `guardrail`
    and `guardrail_signals` (code, field, count; never the text found). The
    agent is never called.
  - Its patterns run on hostile text: keep them linear (a test inspects huge
    inputs).
- **Classification agent** (`agent.py`): Claude Haiku 5.5 at low effort
  (`EMAIL_TRIAGE_AGENT_MODEL`, `_EFFORT`), one fresh session per email, with
  read tools over the email already read and nothing else: no Gmail client, no
  other MCP server. Categories: labels of the active rules plus
  `EMAIL_TRIAGE_AGENT_EXTRA_CATEGORIES`.
  - Passing the guardrail does not make an email trustworthy: everything the
    sender wrote goes between `untrusted_email` markers with a random id
    (`wrap_untrusted()`), without hidden text; new content for the agent must go
    through both.
  - Structured output: `decide` or `ask_user` (reason, question, suggestions).
    `TriagePlanner._pending_reason()` is the single place that turns an output
    into a question: `manipulation_suspected` (first, whatever the category and
    confidence), `uncertain`, `low_confidence`, `unknown_category`,
    `approval_required` (`EMAIL_TRIAGE_ACTIONS_REQUIRING_APPROVAL`, default
    `spam` and `trash`). An unknown category never creates a label.
  - `EMAIL_TRIAGE_MAX_AGENT_CALLS_PER_RUN` (50): the emails above it go to
    review as without agent.
- **Claude not available vs. one failed email**, told apart only in
  `integrations/claude_agent/failures.py`:
  - `ClaudeAgentUnavailable` (credentials, usage limit, overload, 5xx, timeout,
    network, process): the agent is not called again in that run, its emails
    stay in INBOX with no row and no attempt spent, and rules and guardrail go
    on. The report says so (`agent.unavailable`, cause, `left_in_inbox`).
  - `AgentClassificationError` (invalid output, turns exhausted...): the email
    is stored as `failed` and spends an attempt. Its message never carries the
    output.
- **Pending decisions** (`triage_decisions`, `decision_service.py`): created
  with their result in one transaction; meanwhile the email has the review
  label. Statuses `pending`, `resolved`, `superseded` (a later result of the
  same email; a dry run never supersedes a real question); one `pending` per
  email. Sender, subject and date only, never the content.
  - `resolve()` locks the row, checks that the email is where triage left it
    (409 if moved, 404 if gone), plans the answer with the same planner and
    applier in the agent's mode, removes the review label and stores a
    `triage_results` row with source `user`. If anything fails it stays pending.
  - With `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS=false` the answer is stored as
    `resolved` with `resolution_dry_run=true` and Gmail is not touched.
- **Triage runs** (`triage_service.py`): `run(limit, query, labels, dry_run,
  reprocess)` for the API, the dev page and the `run_triage` command, and
  `run_inbox(since, stop, on_started)` for the worker. Both share the same
  steps:
  - The mode is decided once, in `resolve_run_mode()` (`run_mode.py`), per
    origin: `EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS` for the rules and unmatched
    emails, `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS` for agent, quarantine and
    answers. `false` (default) forces a dry run of that origin whatever the
    request asks; `true` lets the request decide. Each origin gets its own
    executor (`_Wiring.executor()`), and the Gmail writer is not built for the
    dry ones; planning, reading and classification only get a `ReadOnlyGmail`.
    Never add `if dry_run` checks to individual methods: keep the writer out
    of dry runs instead.
  - Each run loads one immutable snapshot of the active rules
    (`list_active_rules()`); rule changes during a run apply to the next one.
  - Processed = has a real (`dry_run=false`) `applied`, `needs_review` or
    `quarantined` result: skipped unless `reprocess`; dry runs block nothing in
    manual runs. In worker passes a dry result counts while its origin is dry
    (`RunMode.dry_sources`); once the origin may write, emails still in INBOX
    are done for real. Skipped
    emails are not stored and do not count towards `limit`, the maximum
    number of emails processed. Every reference is collected BEFORE modifying
    anything: archiving while the pages are read would skip emails.
  - Real runs hold `TriageRunLock` (advisory lock in an open transaction,
    released if the process dies); a second one raises `TriageAlreadyRunning`
    (409).
  - A failing email is stored as `failed` and stays in INBOX. If Gmail
    (`_gmail_is_down()`) or the database is not available, the run stops and
    raises, without spending attempts. An email that left the label meanwhile
    is not touched.
  - Each email is read, classified, planned/applied and stored in
    `triage_results` right away (one row per email and run: history), so a
    real run that stops halfway still records what it wrote. Statuses:
    `applied`, `dry_run`, `needs_review`, `quarantined`, `failed` (`no_match`
    only in old rows); sources: `keyword`, `agent`, `guardrail`, `user`,
    `none`; `run_id` is set only for agent runs.
  - `matched_keywords` says which signals of the winning group matched and
    where (`field`: `sender`, `subject`, `body`; `type`, `strength`, `count`).
    Rows from before signals have no type nor strength (`null` in the API).
    `rule_group_id` is a historical id without foreign key: it survives the
    deletion of the group.
- **Worker** (`app/worker`): `main.py` runs `jobs.run_inbox_triage()` every
  `WORKER_TRIAGE_INTERVAL_MINUTES`, with one engine and one HTTP client per
  process and a new Gmail client per pass (so a new token.json is picked up).
  It asks for real runs; `resolve_run_mode()` decides. No error ends the
  loop. SIGTERM/SIGINT finish the emails in progress. It never runs migrations.
  - `worker_state` has one row per task and mode; a dry pass never touches the
    real one. `last_successful_run` is the START of the last pass that
    finished well and never goes back; interrupted or failed passes do not
    move it, nor do the ones where Claude was not available (they end as
    `failed`). `last_error` must never carry email data.
  - `last_failure_reason` (`claude_unavailable`, `gmail_unavailable`, `error`),
    `last_failure_cause` and `last_failure_at` keep the last failure, also
    after later good passes.
  - Without `last_successful_run` a pass covers the whole INBOX; then
    `after:` that time minus `WINDOW_OVERLAP`. The history avoids repeating
    emails (in dry passes, the ones with a dry result).
  - Failed emails are retried from the history while they are in INBOX, up to
    `EMAIL_TRIAGE_MAX_ATTEMPTS`; then `triage.email.given_up` is logged once.
- **Dev page** (`dev_page.py`, `GET /dev/triage`): registered by
  `create_app()` only with `APP_ENV=development`, `include_in_schema=False`,
  plain HTML with every value escaped (email content is untrusted). Its run
  button always launches a dry run; the form is parsed by hand (FastAPI's
  `Form()` would need `python-multipart`).
- **Claude agents:** `ClaudeAgentClient.connect()` opens one Claude Code
  subprocess per session, isolated per user workspace, with no built-in tools
  (`tools=[]`) and no host settings. Tools are in-process MCP servers
  (`create_sdk_mcp_server`) enabled explicitly through `allowed_tools`. The
  classification agent gets read-only tools scoped to the email being
  classified; it never modifies Gmail itself. Email content is untrusted input.
  Session transcripts are kept on purpose (they contain the emails read).
- **Dependencies between components:** `modules/*` may use `integrations/*`,
  `db/*` and `core/*`; integrations never import modules; `core` imports
  nothing from the app except `core.config`.
- **CORS:** `CORSMiddleware` in `api/main.py` with `Settings.cors_origins`
  (`CORS_ORIGINS`, JSON list; default the local Vite dev server). A validator
  rejects `*`; no credentials until auth exists.

## Frontend architecture

- **Monorepo** (`frontend/`, pnpm workspaces + Turborepo): `apps/*` are
  clients with their own UI (`web` today; `desktop` will wrap the web build
  with Tauri, `mobile` will be Expo), `packages/*` are shared. Internal
  packages export TypeScript source (no build step).
- **`packages/core`** is UI-free and DOM-free so React Native can reuse it:
  its tsconfig has no `DOM` lib and its ESLint config forbids `react-dom`,
  `react-router`, Radix, lucide-react and browser globals. Platform pieces are
  injected (`createPreferencesStore(storage)`). Apps import i18n hooks
  (`useTranslation`, `I18nextProvider`) from core. The UI lives in each app.
- **`packages/api-client`** is generated from the backend OpenAPI schema
  (`openapi.json` + `src/schema.ts`): never edit them by hand; regenerate after
  any API change (`pnpm api:generate`). `createApiClient(baseUrl)` returns an
  `openapi-fetch` client; the web instance is `apps/web/src/lib/api.ts`.
- **`packages/tokens`** holds only the design tokens (see below); it depends
  on nothing and nothing UI-related may be added to it.
- **Section registry** (`core/src/sections/registry.ts`): closed list of
  destinations (path, title key, icon name, `minRole`, `inNav`, group). It is
  the single source for routes (`apps/web/src/app/routes.tsx`), the sidebar and
  the chat's future `navigate` targets. Each section maps to a page in
  `pages/sectionPages.ts` (`Record<SectionId, ...>`: missing pages do not
  compile). Icons are names; each app maps them (`layout/sectionIcons.ts`).
- **Roles** `visitor | guest | owner` (`core/src/auth`): the session store
  defaults to `visitor`; the settings menu switches role only in development
  (`import.meta.env.DEV`). Navigation is filtered by role and `RequireRole`
  renders the forbidden page at the same URL. The frontend only hides or
  shows: real authorization belongs to the backend once auth exists. No
  tokens, cookies or credentials in the client stores.
- **Layout slots:** `AppLayout` renders sidebar, content and chat in the
  order from `layoutSlotOrder(sidebarSide)`; mirroring the layout is the
  `sidebarSide` preference, not another layout (default left, no UI for it
  yet). The chat slot is empty. Below `md` the sidebar is an overlay sheet.
- **Chat contracts** (`core/src/chat`, types only, no implementation, not even
  simulated): `ChatTransport.send()` yields `ChatEvent`s (`text_delta`,
  `message_end`, `error`, `action`), independent of the LLM provider;
  `ChatAction` is `navigate` (registry `SectionId` + params) or `point_at`
  (guide anchor id + text); `PresentationMode` is `centered | docked-left |
  docked-right | floating | guide`. Elements the chat may point at carry
  `data-guide="<id>"` (stable kebab-case, unique per page: `page-<section>`,
  `nav-<section>`, `settings`).
- **Design tokens** (`packages/tokens`, `@personal-ai/tokens`): colours
  (light/dark, semantic names), spacing unit, radii and fonts as plain data,
  the only place to edit them. It is its own package, with no dependencies and
  an ESLint rule forbidding any import in its source, so a client consuming
  the tokens pulls in nothing else (not core's zustand/i18next/React). `apps/web/src/theme/tokens-plugin.ts` turns them into CSS variables
  and Tailwind theme values; the mobile app (NativeWind) will consume the
  same data. Do not hard-code colours in components or in `index.css`.
- **Theme:** CSS variables (light on `:root`, dark on `.dark`). Default
  follows `prefers-color-scheme`; the choice (light/dark/system) is persisted
  in `localStorage` under `personal-ai:preferences` (no cookies: no SSR) and
  applied before paint by the inline script in `index.html` (keep its key in
  sync with `PREFERENCES_STORAGE_KEY`; a test checks it).
- **Mascot:** geometry in `core/src/mascot` (single source, states via
  `MascotState`); `components/Mascot.tsx` draws it with `currentColor` and the
  `--mascot-*` tokens, and `lib/favicon.ts` builds the favicon from it.
- **Server data:** TanStack Query provider only (`app/AppProviders.tsx`);
  queries will wrap the api-client.

## Pending decisions (NOT implemented)

Agreed for the classification agent. **None of this exists in the code**: do
not document or use it as if it existed.

- It will have a summary of the most frequent emails, taken from the history:
  senders, type and quantity (e.g. "12 LinkedIn job offers"). No code that
  expects specific emails.
- It will propose improvements to the rules, stored in the database, and the
  user will approve them (today proposals are in memory).
- No notifications of pending decisions, no frontend view of them, no memory
  between runs and no learning from the user's answers.
- A pass over the `needs_review` results with source `none` (from before the
  agent, or above the call limit), removing the review label when classified.
- Text of attached documents is not extracted, so neither the guardrail nor
  the agent sees it.

## Development guidelines

### Typing and data models

- Type hints everywhere; `uv run mypy app` must pass (pydantic plugin on).
- Prefer Pydantic models, dataclasses, `StrEnum` and `Protocol` over loose
  dicts. `Any` only at real boundaries (raw Gmail JSON, MCP tool args/results).
- Use the existing conventions: `X | None`, `collections.abc` types,
  `Annotated[...]` dependency aliases, `ClassVar` for class constants.
- Functions decorated with `@contextmanager` / `@asynccontextmanager` are
  annotated as `Generator[T]` / `AsyncGenerator[T]` (`collections.abc`),
  never `Iterator[T]` / `AsyncIterator[T]`: the decorator drives the
  generator protocol (`throw()`/`aclose()` into the `yield`).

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
- Agent tools return `is_error` results instead of raising; an agent failure
  leaves the email in INBOX, to be tried again: never a lost email.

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
  (loggers under `app.worker`; modules run with `python -m` must pass their
  full name to `get_logger`), `app` (the rest). stdout gets everything
  (`LOG_FORMAT=console|json`); the process's agent file (`setup_logging(agent_log_file=...)`)
  gets only the agent channel.
- **Worker:** `worker.started`, `worker.pass.finished`, `worker.pass.failed`,
  `worker.triage.skipped` (lock taken), `worker.stopped`.
- **Triage runs and rules:** `triage.run.started` / `triage.run.finished`
  (`triage.run.stopped` if emails were left)
  (bound `batch_id`, requested/effective dry run, totals), `triage.result.saved`
  per stored row, `triage.planned` (dry run) or `triage.applied` per decision,
  `triage.no_match`; with the agent, `triage.quarantined` (signals),
  `agent.manipulation_suspected`, `triage.decision.created` /
  `triage.decision.resolved` (agent channel, with the `run_id`),
  `triage.agent.limit_reached` (once per run), `triage.agent.unavailable`
  (cause, emails left); rule changes log `keyword_rules.group.*`,
  `keyword_rules.signals.*` and `keyword_rules.proposal.approved`. Ids,
  statuses, labels, types and counts only: never the subject, sender or body,
  nor the value of a signal (a sender signal may be somebody's address), nor
  the texts written by the agent (question, reasoning, unknown categories). The
  engine uses `hide_parameters=True` so database errors carry no row values.
- **Agents:** wrap each agent execution in `agent_run(agent_id, ...)` (binds
  `run_id`, logs `agent.run.started` / `agent.run.finished` with status and
  duration) and wrap every agent tool with `logged_tool` (`tool.called`,
  `tool.completed`, `tool.failed`). Filtering one `run_id` must reconstruct the
  whole execution: tools, SDK session result (`agent.session.finished`: turns,
  cost, usage) and the decision applied (`triage.applied`).

### Frontend

- TypeScript `strict` (shared `packages/config/tsconfig`, with
  `noUncheckedIndexedAccess`); `pnpm check` and `pnpm format:check` must pass.
- No visible text in components (labels, aria texts included): add the key to
  both `core/src/i18n/locales/es.json` and `en.json` (a test checks they have
  the same keys; ESLint's `i18next/no-literal-string` catches JSX text).
- Never put secrets in the frontend or in `VITE_*` variables: they are public
  in the bundle. `VITE_API_URL` is the only one today.
- New destinations go into the section registry, never as hand-written routes
  or sidebar entries.
- shadcn/ui components are added with `pnpm dlx shadcn@latest add <name>` from
  `apps/web` and then owned by the repo: check the dependencies it adds, keep
  texts translated and remove any cookie persistence.
- Tests: Vitest, next to the code (`*.test.ts(x)`). `core` runs in Node; the
  web runs in jsdom with Testing Library, rendering the real app at a URL with
  `src/test/renderApp.tsx` (memory router, real providers). `src/test/setup.ts`
  resets stores, `localStorage` and i18n after each test.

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
  user and getting explicit approval. This applies to the backend and the
  frontend.
- Before proposing one: explain why it is needed, check whether the current
  dependencies already cover it, and describe its architectural impact.
- Backend: use `uv add` / `uv add --dev` / `uv remove` so `pyproject.toml` and
  `uv.lock` stay in sync; commit both. Dev-only tools go in
  `[dependency-groups] dev`.
- Frontend: install with pnpm in the package that uses it
  (`pnpm --filter <package> add [-D] <dep>`, root tools with `pnpm add -Dw`)
  and commit `pnpm-lock.yaml`. Anything added to `packages/core` must work in
  React Native. TypeScript stays on 6.0.x while typescript-eslint requires
  `<6.1`.

Current backend runtime dependencies: alembic, asyncpg, claude-agent-sdk,
fastapi, httpx, pydantic-settings, sqlalchemy[asyncio], structlog, tenacity,
uvicorn[standard]. Dev: google-auth-oauthlib, mypy, pytest, pytest-asyncio, ruff.

Current frontend dependencies:

- root (dev): turbo, typescript, prettier.
- `packages/config`: eslint, @eslint/js, typescript-eslint,
  eslint-plugin-react-hooks, eslint-plugin-react-refresh,
  eslint-plugin-i18next, eslint-config-prettier, globals.
- `packages/tokens`: none. Dev: eslint, typescript.
- `packages/core`: zustand, i18next, react-i18next (peer: react). Dev: react,
  @types/react, vitest, eslint, typescript.
- `packages/api-client`: openapi-fetch. Dev: openapi-typescript, eslint,
  globals, typescript.
- `apps/web`: react, react-dom, react-router, @tanstack/react-query, radix-ui,
  class-variance-authority, clsx, tailwind-merge, lucide-react. Dev: vite,
  @vitejs/plugin-react, tailwindcss, @tailwindcss/vite, tw-animate-css,
  vitest, jsdom, @testing-library/react, @testing-library/jest-dom,
  @testing-library/user-event, @types/react, @types/react-dom, eslint,
  globals, typescript.

## Prompts

Every prompt used to build the project is saved in `prompts/`, in both
`prompts_EN.md` and `prompts_ES.md`, oldest first, never overwriting earlier
ones. Each entry starts with `## YYYY-MM-DD_HH-mm-ss — <title>`, and both files
must contain the same instructions.
