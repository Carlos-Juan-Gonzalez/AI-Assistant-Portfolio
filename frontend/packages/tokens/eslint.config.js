import base from "@personal-ai/config/eslint/base";
import { defineConfig } from "eslint/config";

export default defineConfig(base, {
  // Tokens are plain data consumed by every client: the source imports nothing.
  files: ["src/**"],
  rules: {
    "no-restricted-imports": [
      "error",
      { patterns: [{ group: ["*"], message: "@personal-ai/tokens must stay dependency-free." }] },
    ],
  },
});
