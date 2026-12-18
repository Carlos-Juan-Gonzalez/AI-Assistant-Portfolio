import react from "@personal-ai/config/eslint/react";
import { defineConfig } from "eslint/config";

const webOnly = ["react-dom", "react-dom/*", "react-router", "react-router-dom", "lucide-react"];

export default defineConfig(react, {
  // core is shared with React Native: no DOM, no web UI or routing libraries.
  rules: {
    "no-restricted-imports": [
      "error",
      {
        paths: webOnly.map((name) => ({ name, message: "packages/core must stay UI-free." })),
        patterns: [
          {
            group: ["@radix-ui/*", "radix-ui", "react-dom/*"],
            message: "packages/core must stay UI-free.",
          },
        ],
      },
    ],
    "no-restricted-globals": [
      "error",
      "window",
      "document",
      "localStorage",
      "sessionStorage",
      "navigator",
    ],
  },
});
