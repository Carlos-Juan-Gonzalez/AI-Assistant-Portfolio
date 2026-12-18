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
first and hands the rest to a Claude agent (Claude Agent SDK), then applies the
resulting labels/actions on Gmail. The frontend is a pnpm + Turborepo
monorepo; the web app is the first client, later wrapped by a desktop app
(Tauri) and joined by a mobile app (Expo/React Native) on the same backend.

Status: `emails`, the Gmail integration, the Claude Agent SDK connection and the
`email_processing` module (keyword rules + triage agent) exist and are unit
tested. `modules/auth/` and `worker/` are empty placeholders. The triage
pipeline is not wired to any route or worker yet, and keyword rules live in
memory (`rules/store.py`, provisional). The web frontend has its structure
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
(also in Docker, through the `../logs` bind mount).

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
├── logs/                       # created at runtime: agents.jsonl, rotating (git-ignored)
└── backend/
    ├── pyproject.toml, uv.lock, Dockerfile, docker-compose.yml (api + db), alembic.ini, .env.example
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
            ├── unit/           # conftest.py (fixtures), fakes.py (FakeGmail, FakeAgent...), test_*.py (incl. test_cors.py)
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
