# Development image for the web app (Vite dev server). No production stage yet.
FROM node:26-alpine

RUN npm install --global pnpm@12.30.1

WORKDIR /app

# Dependency manifests first, so the install layer is cached until they change.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/
COPY packages/core/package.json packages/core/
COPY packages/api-client/package.json packages/api-client/
COPY packages/config/package.json packages/config/
COPY packages/tokens/package.json packages/tokens/
RUN pnpm install --frozen-lockfile

COPY . .

EXPOSE 5173

# The source is bind-mounted in Compose; node_modules live in container volumes.
# The install is a no-op unless the lockfile changed since the image was built.
CMD ["sh", "-c", "pnpm install --frozen-lockfile --prefer-offline && pnpm --filter @personal-ai/web dev"]
