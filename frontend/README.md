# frontend

Clients of Personal AI, the portfolio and personal assistant. A pnpm +
Turborepo monorepo: today it holds the **web app** structure (layout, theme,
i18n, registry-driven routes, role preparation) and the shared packages. There
is no business content yet: pages show only their translated title.

> **Not implemented yet:** chat (only its contracts exist), email views,
> authentication, the desktop app (Tauri) and the mobile app (Expo).

## Structure

```text
frontend/
├── apps/
│   └── web/                 # Vite + React + TypeScript, Tailwind CSS 4 + shadcn/ui
│       ├── index.html       # inline script: applies the saved theme before the first paint
│       └── src/
│           ├── app/         # providers (TanStack Query, i18n), routes from the registry, theme, stores
│           ├── layout/      # AppLayout (slots), AppSidebar, SettingsMenu, ChatSlot (empty)
│           ├── routing/     # RequireRole guard
│           ├── pages/       # one empty page per section + 404 + forbidden
│           ├── components/  # Mascot (SVG icon), ui/ (shadcn components)
│           ├── theme/       # Tailwind plugin that reads the design tokens
│           └── lib/         # api client instance, favicon, cn()
├── packages/
│   ├── core/                # shared logic, no UI and no DOM (reused by React Native)
│   ├── tokens/              # design tokens (colours, spacing, radii, fonts): plain data, no dependencies
│   ├── api-client/          # typed client generated from the backend's OpenAPI schema
│   └── config/              # shared tsconfig (strict), ESLint and Prettier
├── Dockerfile               # development image (Vite dev server)
└── docker-compose.yml       # `web` service (included by the root docker-compose.yml)
```

Future clients: `apps/desktop` (Tauri) will wrap the `apps/web` build;
`apps/mobile` (Expo) will have its own UI on top of `packages/core` and
`packages/tokens`.

## Getting started

Requirements: Node.js 24 or later and pnpm 12 (`npm install --global pnpm@12`).

```bash
cd frontend
pnpm install
pnpm dev             # http://localhost:5173 (the API must allow this origin: CORS_ORIGINS)
```

| Command                                      | What it does                                          |
| -------------------------------------------- | ----------------------------------------------------- |
| `pnpm dev`                                   | Vite dev server for `apps/web`                        |
| `pnpm build`                                 | Production build (`apps/web/dist`)                    |
| `pnpm lint` / `pnpm typecheck` / `pnpm test` | ESLint, `tsc --noEmit`, Vitest (all packages)         |
| `pnpm check`                                 | lint + typecheck + test                               |
| `pnpm format` / `pnpm format:check`          | Prettier                                              |
| `pnpm api:generate`                          | Regenerate `packages/api-client` from the running API |

Run a single package with a filter, e.g. `pnpm --filter @personal-ai/core test`.

### Configuration

| Variable       | Where                                                                                            | Default                 |
| -------------- | ------------------------------------------------------------------------------------------------ | ----------------------- |
| `VITE_API_URL` | `apps/web/.env.development` (committed), override in `.env.development.local` or the environment | `http://localhost:8000` |

`VITE_*` variables are embedded in the browser bundle: **never put secrets in
them**.

### Docker

From the repository root, `docker compose up --build -d` starts the API, the
database and the `web` service (Vite dev server on <http://localhost:5173>,
source mounted as a volume, file polling for hot reload on Windows/macOS).
`cd frontend && docker compose up --build -d` starts only the web.

`node_modules` live in container volumes. After changing dependencies, rebuild
and renew them: `docker compose up --build -d --renew-anon-volumes web`.

## Architecture

- **`packages/core`** holds everything that is not UI: roles and session,
  section registry, preferences (theme, language, layout), i18n, chat
  contracts and the mascot's geometry. It has no `DOM` lib and
  ESLint forbids web UI/routing imports and browser globals, so the mobile app
  can reuse it. Platform pieces are injected (e.g. the preferences storage:
  `localStorage` on web).
- **Section registry** (`core/src/sections/registry.ts`): the closed list of
  destinations (path, translation key, icon, minimum role, sidebar group). It
  is the single source for the web routes, the sidebar and, in the future, the
  chat's allowed `navigate` targets. `apps/web/src/pages/sectionPages.ts` maps
  each section to its page (a missing page does not compile).
- **Roles** `visitor | guest | owner`: the session store defaults to `visitor`;
  in development the settings menu switches role. Navigation is filtered by
  role and `RequireRole` shows the "forbidden" page at the same URL. This only
  hides UI: the backend authorizes requests once auth exists.
- **Layout slots:** `AppLayout` renders three slots (sidebar, content, chat)
  in the order given by the `sidebarSide` preference (default left; the chat
  takes the opposite side). The chat slot is empty. On small screens the
  sidebar becomes an overlay.
- **Theme:** CSS variables generated from the tokens (light on `:root`, dark
  on `.dark`). Default: `prefers-color-scheme`; the user's choice is stored in
  `localStorage` (`personal-ai:preferences`) and applied by an inline script in
  `index.html` before React loads (no flash).
- **Design tokens** (`packages/tokens`, `@personal-ai/tokens`): colours,
  spacing, radii and typography as plain data, in their own package with no
  dependencies (ESLint forbids imports in its source), so consuming them pulls
  in nothing else. The web's Tailwind plugin
  (`apps/web/src/theme/tokens-plugin.ts`) turns them into CSS variables and
  utilities; the mobile app (NativeWind) will consume the same values.
- **i18n:** i18next + react-i18next, Spanish and English in
  `core/src/i18n/locales/*.json` (same keys, checked by a test). The browser
  languages choose the initial language; the settings menu overrides it.
  Translation keys are type-checked. Apps import `useTranslation` from
  `@personal-ai/core`.
- **API client** (`packages/api-client`): `openapi.json` (snapshot of the
  backend schema) and `src/schema.ts` are generated, never edited by hand.
  `createApiClient(baseUrl)` returns a typed `openapi-fetch` client; the web
  instance is `apps/web/src/lib/api.ts`. No view uses it yet.

### Contracts prepared for the chat (not implemented)

Defined in `core/src/chat` and `core/src/guide`, with no implementation (not
even a simulated one):

- `ChatTransport.send(request, { signal })` returns an `AsyncIterable` of
  `ChatEvent`: `text_delta`, `message_end`, `error` and `action`. It is
  independent of the LLM provider.
- `ChatAction`: `navigate` (a registry `SectionId` plus path params) and
  `point_at` (a guide anchor id and the text to show).
- `PresentationMode`: `centered`, `docked-left`, `docked-right`, `floating`,
  `guide`.
- **Guide anchors:** elements the chat may point at carry
  `data-guide="<id>"` (stable kebab-case ids, unique per page, e.g.
  `page-projects`, `nav-emails`, `settings`).

### Mascot

`core/src/mascot` holds the SVG geometry (square viewBox, one face per state;
only `idle` exists). `apps/web/src/components/Mascot.tsx` draws it with
`currentColor` and the `--mascot-*` tokens, and the favicon is generated from
the same shapes. Replace the shapes there to change the character.

## Guidelines

- TypeScript `strict` (plus `noUncheckedIndexedAccess`) everywhere.
- No visible text in components: add it to both `es.json` and `en.json`
  (ESLint's `i18next/no-literal-string` catches JSX text).
- `packages/core` stays UI-free and DOM-free.
- Tests: Vitest next to the code (`*.test.ts(x)`); `core` runs in Node, the web
  in jsdom with Testing Library (`src/test/renderApp.tsx` renders the real app
  at a URL).
- Dependencies are installed in the package that uses them
  (`pnpm --filter <package> add <dep>`), with approval; commit `pnpm-lock.yaml`.
