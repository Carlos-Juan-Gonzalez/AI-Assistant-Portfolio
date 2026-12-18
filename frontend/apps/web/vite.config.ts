import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ mode }) => {
  // "" prefix: also reads non-VITE_ variables (process env included); none reach the client.
  const env = loadEnv(mode, ".", "");

  return {
    plugins: [react(), tailwindcss()],
    resolve: { tsconfigPaths: true },
    server: {
      host: env.DEV_HOST ?? "localhost",
      port: 5173,
      strictPort: true,
      // Docker on Windows/macOS: bind mounts do not forward file events.
      watch: env.DEV_WATCH_POLLING === "true" ? { usePolling: true, interval: 300 } : undefined,
    },
    // SPA: the dev and preview servers answer every unknown path with index.html.
    appType: "spa",
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      css: false,
    },
  };
});
