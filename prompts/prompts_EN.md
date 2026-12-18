# Prompts (EN)

Prompts used to build the project, oldest first. Each entry starts with its creation date and time (`YYYY-MM-DD_HH-mm-ss`). The Spanish version is in `prompts_ES.md` and must stay in sync.

## 2026-12-16_10-41-00 — Email classification agent

We are going to create an agent responsible for classifying messages that could not be classified programmatically using keyword rules.

The agent itself will not perform the initial classification. This will happen beforehand, and only messages that could not be classified by the programmatic system will be passed to the agent.

The agent will have the following tools:

- `classify_by_keywords`: Executes the programmatic classification rules.
- `get_email_details`: Retrieves the full email content.
- `list_available_labels`: Retrieves the available Gmail labels.
- `apply_label`: Applies a Gmail label.
- `mark_as_read`: Marks a message as read.
- `move_to_spam`: Moves a message to spam.
- `move_to_trash`: Moves a message to the trash. This action requires user authorization, so it will not directly call the Gmail API. Instead, it will move the message to the `Trash` label, allowing us to recover it later through the frontend and decide what to do with it.

### Workflow

The structure will be as follows:

1. **Email ingestion:** Emails are retrieved by the worker.
2. **Programmatic classification:** The keyword rules are applied to classify incoming messages.
3. **Automatic processing:** Messages successfully classified by the programmatic system are processed automatically.
4. **LLM classification:** Messages that could not be classified are passed to an LLM. The agent will analyze their content, context, and intent.
5. **Structured result:** The agent will return a structured result containing:
   - The expected category.
   - The action to be performed.
   - A confidence score indicating how reliable the classification is.
   - A brief explanation of the decision, which will be recorded in the logs.
6. **Action execution:** Finally, the corresponding actions will be executed through the Gmail API.

These actions will include applying labels, marking messages as read, archiving messages when necessary, moving messages to spam when appropriate, and applying the `Trash` label to messages that should be deleted.

---

## 2026-12-16_11-01-53 — Project documentation (CLAUDE.md) and structured logging system

I want you to analyze the existing project and prepare a `CLAUDE.md` file together with a structured logging system, particularly focused on tracking AI agent activity.

Do not start implementing anything until you have inspected the repository and identified its current architecture.

### 1. CLAUDE.md

Create a `CLAUDE.md` file containing the essential information and development guidelines for this project.

It must include:

- **Project overview:** A brief description of the application, its purpose and its main functionality.
- **Initialization commands:** Basic commands required to initialize, run and work with the project.
- **Project structure:** A description of the current directory and module structure.
- **Architecture:** Important architectural decisions, conventions and dependencies between components.
- **Development guidelines:** Coding standards, typing requirements, error handling and dependency injection conventions.
- **Protected resources:** Files and configurations that must not be modified without authorization.
- **Dependency management:** Rules regarding the introduction or modification of dependencies.

#### Project structure maintenance

The project structure documented in `CLAUDE.md` must always reflect the actual repository.

Whenever new components, modules or files are introduced, review the existing structure and update the documentation if necessary.

Do not document hypothetical components as if they already existed.

### 2. Architecture and Technical Conventions

Document and preserve the following architectural requirements:

#### Python and typing

- Use type hints throughout the codebase.
- Prefer strongly typed interfaces and structured data models.
- Avoid unnecessary use of `Any`.
- Use the existing typing conventions consistently.

#### Dependency injection and database sessions

- Use dependency injection for database access.
- Follow the existing session factory architecture.
- Inject database sessions into repositories and services where appropriate.
- Avoid creating database sessions arbitrarily inside business logic.
- Maintain proper session lifecycle and transaction management.

#### Error handling and retries

- Use `tenacity` for retryable external API operations.
- Implement appropriate retry policies for transient API failures.
- Use exponential backoff where appropriate.
- Avoid retrying non-recoverable errors or non-idempotent operations without safeguards.
- Handle exceptions explicitly and consistently.

#### Project-specific modules

Pay particular attention to the existing architecture and responsibilities of:

- Gmail integration.
- Gmail agents.
- Email processing.
- Email-related exceptions.
- Keyword rules and programmatic classification.
- Email repositories, services and tools.

Inspect the actual implementation of these components before documenting their responsibilities or relationships.

### 3. Structured Logging System

Design and implement a structured logging system using **structlog**.

The logging system must cover the entire application, with particular attention to AI agents.

#### General logging requirements

- Use `structlog` as the standard logging library.
- Never use `print()` for debugging or application logging.
- Use structured key-value logs.
- Include timestamps, severity levels and relevant contextual information.
- Log exceptions with their traceback.
- Avoid duplicate or unnecessary logging.
- Never expose credentials, API keys, OAuth tokens or other sensitive information.

#### Agent logging

Every operation performed by an agent must be traceable.

The logging system should capture, whenever applicable:

- Agent initialization and execution.
- Agent identifier.
- Execution or correlation ID.
- Input email identifiers.
- Tools invoked.
- Tool execution arguments, excluding sensitive information.
- Tool execution results.
- Classification decisions.
- Selected category and action.
- Confidence scores.
- Classification reasoning or decision summary.
- Errors and exceptions.
- Execution duration.
- Final execution status.

It must be possible to reconstruct the sequence of operations performed during an agent execution.

#### Log organization

Organize logs logically so that agent activity can be distinguished from general application and worker activity.

Evaluate the existing Docker and application setup before deciding how logs should be stored and exposed.

Ensure logs remain accessible during development and do not introduce unnecessary infrastructure or dependencies.

### 4. Security and Protected Files

The following resources are strictly protected:

- `credentials.json`.
- OAuth credentials and token files.
- API keys.
- `.env` files.
- Any other files containing authentication information or secrets.

**Do not modify, overwrite, delete, regenerate or expose these resources without explicit user authorization.**

This restriction also applies to modifying authentication scopes or OAuth configuration.

### 5. Dependency Management

Do not install, remove, upgrade or downgrade dependencies without notifying me and obtaining explicit approval.

Before proposing a new dependency:

1. Explain why it is necessary.
2. Check whether existing dependencies can provide the required functionality.
3. Explain its architectural impact.
4. Wait for my approval before making changes.

### 6. Implementation Workflow

Follow this process:

1. Inspect the complete existing project structure.
2. Identify the current architecture and relevant modules.
3. Review existing logging implementations and conventions.
4. Identify any missing information required to document the project accurately.
5. Ask me questions if important architectural decisions or project details are unclear.
6. Propose the logging architecture before implementing it if significant decisions are required.
7. Create or update `CLAUDE.md` based on the actual repository.
8. Implement the structured logging system using `structlog`.
9. Integrate logging into the relevant application components, particularly agents, tools and workers.
10. Add or update tests where appropriate.
11. Review the project structure and update `CLAUDE.md` to reflect the final implementation.

### 7. General Restrictions

- Do not make assumptions about undocumented architecture.
- Do not unnecessarily restructure existing modules.
- Do not duplicate existing functionality.
- Do not introduce dependencies without approval.
- Do not modify protected configuration or credential files.
- Do not use `print()` under any circumstances for application logging.
- Do not make changes outside the scope of this task without discussing them first.

Before finishing, provide a summary of the changes, the logging architecture implemented, the files modified and any outstanding decisions.

### 8. Save Prompts

All prompts used to create the project (like this one) must be saved in the existing `prompts/` directory located at the project root.

- Save the Spanish version in `prompts/prompts_ES`.
- Save the English version in `prompts/prompts_EN`.
- Each prompt must include its creation date and time.
- Preserve previous prompts rather than overwriting them (and change the format of the existing ones).
- Keep both language versions synchronized, ensuring they represent the same instructions and task.
- Use a consistent date and time format: `YYYY-MM-DD_HH-mm-ss`.

---

## 2026-12-16_11-20-30 — README structure and documentation rule

Let's leave the OAuth refresh token as it is for now.

Structure the README and add to CLAUDE.md that the project structure in the README must be updated whenever it changes.

## 2026-12-18_11-31-18 — Web frontend structure (monorepo), CORS and Docker

Let's start the project's frontend. The application will be both my portfolio and my personal assistant, and in the future it will have three clients connected to the same backend: **web**, **desktop** (Tauri, wrapping the web build) and **mobile** (React Native with Expo).

The goal of this task is to set up the **structure** of the web frontend, ready for everything that will be built later, without content or business features:

- **In scope:** monorepo, shared configuration, layout (central container and sidebar), light/dark theme, i18n, routes reachable from the browser with role preparation, chat types and extension points, mascot SVG icon, CORS in the backend and Docker changes.
- **Out of scope:** sample portfolio content, chat functionality (not even simulated), email views, auth, Tauri and Expo.

Do not start implementing anything until you have inspected the repository (especially `CLAUDE.md`, `README.md`, `frontend/README.md`, `backend/app/api/main.py`, `backend/app/core/config.py` and the Docker configuration) and proposed the plan and the dependencies to me.

### 1. User roles (preparation)

The website will have three access levels. **Authentication does not exist yet** and is not implemented in this task, but the structure must be ready for it:

- **Visitor (no auth):** sees the portfolio landing page.
- **Guest (`guest`, authenticated, e.g. recruiters):** sees the landing page and, in the future, a limited chatbot.
- **Owner (`owner`, me):** gets the full assistant (chat, emails, triage...).

Requirements:

- Define the role type (`visitor | guest | owner`) and a minimal session provider/hook that returns `visitor` by default and allows switching roles in development.
- Prepare a minimal role-based route guard and filter the navigation by role. The frontend only hides or shows: real security will be the backend's responsibility once auth exists.
- Do not implement login, tokens, cookies or real sessions.

### 2. Monorepo structure

Create the monorepo inside `frontend/` with **pnpm workspaces** and **Turborepo**:

- `apps/web`: web application with **Vite + React + TypeScript**.
- `packages/core`: shared logic **without UI** (types, state, hooks, section registry, i18n, chat contracts). It must not import anything from the DOM or from web UI libraries, because React Native will reuse it.
- `packages/api-client`: API types and client generated from FastAPI's OpenAPI (`/openapi.json`), with a script to regenerate them. It is only generated and left ready to use; no views consuming it are built.
- Shared TypeScript (`strict` mode), ESLint and Prettier configuration.

Do not create `apps/desktop` or `apps/mobile` yet; just make sure the structure allows adding them (Tauri will reuse `apps/web`; Expo will have its own UI on top of `packages/core`).

### 3. Technologies

- **Styles:** Tailwind CSS + shadcn/ui on web. Mobile will use NativeWind + React Native Reusables, so the **design tokens** (colours, spacing, radii, typography) must be defined in a single shareable place and consumed from the Tailwind configuration.
- **Server data:** TanStack Query (provider configured only).
- **Client state:** Zustand (in `packages/core`).
- **Routing:** React Router.
- **i18n:** i18next + react-i18next (React Native compatible). Spanish and English from the start, texts in per-language files, browser language detection and a manual selector. No visible text written directly in components.
- **Tests:** Vitest + Testing Library.

### 4. Interface (layout)

The interface must be **as simple as possible**:

- **Central container** where the current route renders. Pages stay empty (only their structure and the translated title), with no sample content.
- **Collapsible sidebar** (claude.ai style) with navigation between sections, generated from the section registry and filtered by role. At the bottom, the page settings. It must be collapsible.
- **Settings:** for now only theme (light / dark / system) and language.
- **Theme:** CSS variables. By default the browser's `prefers-color-scheme` is respected; the user's choice is stored in `localStorage` (no cookies needed while there is no server-side rendering). No theme flash on load.
- The layout is made of **configurable slots** (sidebar, content, chat), so moving the sidebar to the right and the chat to the left is a preference, not another layout. Prepare that preference even though only the default arrangement is used for now (sidebar on the left).
- The **chat slot** exists in the layout but stays empty.
- Responsive design: on small screens the sidebar becomes an overlay menu.

### 5. Routes

- Every section must be **reachable directly from the browser** by URL (deep links, page reload and back/forward buttons working).
- Initial routes, without content: portfolio sections (`/`, `/projects`, `/projects/:id`, `/experience`, `/contact`) and assistant sections for `owner` (`/assistant`, `/emails`).
- 404 page and a page or redirect for unauthorized access depending on the role.
- Routes are defined from the **section registry** (point 6), not duplicated by hand.
- The development server and any production server configured in Docker must return `index.html` for SPA routes.

### 6. Section registry and chat contracts (preparation only)

In the future the chat will be able to guide the user around the website: offer to take them to a section, scroll, highlight elements and explain them with a speech bubble next to the floating mascot, which will be able to move and dock left or right. **None of this is implemented now**; only the contracts are left in place so the structure does not have to be redone:

- **Section registry** in `packages/core`: closed list of navigable destinations with their route, translation key, icon and minimum required role. It is the single source for routes, the sidebar and, in the future, the chat's allowed destinations.
- **Chat types** in `packages/core`, without implementation:
  - Transport interface (`ChatTransport`) for streaming events: text chunks, end of message, error and action. No real or simulated implementation. It must be independent of the LLM provider.
  - Action types: `navigate` (registry destination) and `point_at` (element id and text).
  - Presentation modes: `centered`, `docked-left`, `docked-right`, `floating`, `guide`.
- **Guide anchors:** documented convention of marking pointable elements with `data-guide="<id>"`. The registry and positioning do not need to be implemented.

### 7. Chat mascot (SVG)

- Create a simple SVG icon component: a minimal character (a circle with eyes and a smile), with a square `viewBox`, scalable and using `currentColor` / theme variables so it works in light and dark mode.
- It must live in a single component or source file so it can easily be replaced by another SVG in the future and gain states later (e.g. thinking, talking).
- Use it only as an icon (e.g. in the sidebar or the favicon), without chat logic.

### 8. Backend: CORS

- Add `CORSMiddleware` in `backend/app/api/main.py` with origins configurable from `Settings` (`backend/app/core/config.py`), e.g. `CORS_ORIGINS` as a list.
- By default, only the local Vite development server origins. No `*`.
- Add the variable to `backend/.env.example` with example values.
- Add a test checking that an allowed origin receives the CORS headers and a disallowed one does not.
- The API base URL in the frontend is configured with an environment variable (`VITE_API_URL`).

### 9. Docker

- Review `backend/Dockerfile` and `backend/docker-compose.yml` and apply the changes needed for the frontend: for example, a `Dockerfile` in `frontend/` and a service for the Vite development server in Compose, with the code mounted as a volume and `VITE_API_URL` pointing to the API.
- Pass `CORS_ORIGINS` to the API service.
- Evaluate the current configuration before deciding; if there are several reasonable options (Compose service versus running the frontend on the host, location of `docker-compose.yml`), explain them to me and ask.
- Add a `.dockerignore` for the frontend (`node_modules`, builds, etc.).

### 10. Dependencies

Apply the dependency management rules of `CLAUDE.md` to the frontend too. In addition:

- Present the full list of frontend dependencies (runtime and development) grouped by monorepo package, stating their impact on what will be shared with React Native, and wait for my approval.
- Do not add dependencies that will only be needed in the future (e.g. Framer Motion, Floating UI).
- The backend needs no new dependency for CORS (FastAPI already includes `CORSMiddleware`).

No secrets in the frontend or in `VITE_*` variables (they are public in the build).

### 11. CLAUDE.md update

Besides keeping the project structure up to date as `CLAUDE.md` already requires, add to the document what this task introduces and it does not cover yet:

- **Overview and status:** the frontend is no longer a placeholder; describe what exists (web structure) and what does not (chat, auth, Tauri, Expo).
- **Frontend commands:** install, development, build, lint, type check, tests and regenerating the API client; and how to run the frontend with Docker.
- **Frontend architecture:**
  - Monorepo (`apps/*`, `packages/*`) and what goes in each package.
  - `packages/core` without DOM or web UI libraries, to reuse it in React Native; the UI lives in each app.
  - `packages/api-client` generated from the backend's OpenAPI: not edited by hand and regenerated when the API changes.
  - Section registry as the single source of routes, navigation and chat destinations.
  - Roles (`visitor | guest | owner`): the frontend only hides or shows; real authorization will belong to the backend.
  - Layout made of configurable slots (sidebar, content, chat) and the arrangement preference.
  - Chat contracts (transport, `navigate`/`point_at` actions, presentation modes), independent of the LLM provider, and the `data-guide` convention.
  - Design tokens in a single place, shareable with NativeWind on mobile.
  - Theme (CSS variables, `prefers-color-scheme`, `localStorage`).
- **Frontend guidelines:** TypeScript `strict`, no visible text outside the i18n files (ES and EN always in sync), no secrets in `VITE_*`, Vitest testing conventions.
- **Backend architecture:** CORS configured with `CORS_ORIGINS` from `Settings`, no `*`.
- **Dependency management:** extend the existing section to the frontend (install with pnpm in the right package, commit `pnpm-lock.yaml`) and add the list of current frontend dependencies next to the backend ones.

Also replace `frontend/README.md` with the real frontend documentation and document `CORS_ORIGINS` and `VITE_API_URL` in `README.md`. Prepared contracts are documented as contracts, not as features.

### 12. Implementation workflow

Follow this process:

1. Inspect the full project structure and the existing documentation.
2. Review the API configuration (`main.py`, `config.py`) and Docker.
3. Ask me questions if there are important architectural decisions that are unclear.
4. Propose the plan, the monorepo structure and the dependency list, and wait for my approval.
5. Create the monorepo and the shared configuration.
6. Implement `packages/core` (roles and minimal session, section registry, chat contracts, i18n) and `packages/api-client`.
7. Implement `apps/web`: layout, sidebar, theme, language, routes, role guard, empty pages, 404 and mascot SVG.
8. Implement CORS in the backend with its test.
9. Apply the Docker changes.
10. Add frontend tests for the `core` logic (section registry, role filtering, theme) and the layout/routes.
11. Run the frontend lint, type check and tests, and the backend ones with the `CLAUDE.md` commands.
12. Update `CLAUDE.md` and the READMEs to reflect the final implementation.

### 13. Scope

- Do not restructure existing backend modules without need.
- Do not create sample portfolio content or filler text beyond the navigation titles.
- Do not implement chat functionality (not even a simulated transport), email views, auth, Tauri or Expo.
- Do not make changes outside the scope of this task without asking first.

Before finishing, deliver a summary of the changes, the implemented frontend structure, the modified files, the commands to run it and the pending decisions.

## 2026-12-18_11-45-25 — Answers to the web frontend plan

Answers to the plan and dependency proposal of the previous entry:

Update all dependencies (use the latest versions of the proposed list).

1. Compose location: A (a root `docker-compose.yml` that includes `backend/docker-compose.yml` and `frontend/docker-compose.yml`). So far Windows has had no performance problems, and it is better in the long run.
2. Production server in Docker: development only.
3. Node version on the host: update Node; the installed one was for some tests I did, not meant for this project.

## 2026-12-18_12-17-43 — Design tokens in their own package and commit

I have been looking at what you were doing while you did it and it is all fine. Since the design tokens are consumed by both mobile and web, I would like them out of `packages/core`, split into their own package, because I do not want consuming the design tokens to drag in unnecessary dependencies. Split them out and make the commit; I will open the pull request.
