import i18next from "eslint-plugin-i18next";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import { defineConfig } from "eslint/config";

import base from "./base.js";

/** Rules for React code (web apps; core reuses them without the DOM). */
export default defineConfig(base, reactHooks.configs.flat.recommended, {
  files: ["**/*.tsx"],
  plugins: { "react-refresh": reactRefresh, i18next },
  rules: {
    "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    // Visible text lives in the i18n files (packages/core/src/i18n/locales).
    "i18next/no-literal-string": ["error", { mode: "jsx-text-only" }],
  },
});
