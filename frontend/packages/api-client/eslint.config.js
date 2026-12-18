import base from "@personal-ai/config/eslint/base";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";

export default defineConfig(
  base,
  globalIgnores(["src/schema.ts"]), // generated
  { files: ["scripts/**"], languageOptions: { globals: globals.node } },
);
