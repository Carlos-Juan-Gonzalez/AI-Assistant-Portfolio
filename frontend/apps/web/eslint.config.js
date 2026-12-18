import react from "@personal-ai/config/eslint/react";
import { defineConfig } from "eslint/config";
import globals from "globals";

export default defineConfig(
  react,
  { languageOptions: { globals: globals.browser } },
  {
    // shadcn/ui components export variants and hooks next to components by design.
    files: ["src/components/ui/**"],
    rules: { "react-refresh/only-export-components": "off" },
  },
);
