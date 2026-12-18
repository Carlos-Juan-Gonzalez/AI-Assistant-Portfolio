/**
 * Tailwind plugin that turns the shared design tokens (@personal-ai/tokens)
 * into CSS variables (light on :root, dark on .dark) and theme utilities
 * (bg-background, text-muted-foreground, rounded-lg, font-sans...).
 * Tokens are only edited in packages/tokens.
 */
import { COLOR_TOKEN_NAMES, tokens } from "@personal-ai/tokens";
import plugin from "tailwindcss/plugin";

const cssVars = (values: Record<string, string>, prefix: string) =>
  Object.fromEntries(Object.entries(values).map(([name, value]) => [`--${prefix}${name}`, value]));

export default plugin(
  ({ addBase }) => {
    addBase({
      ":root": {
        ...cssVars(tokens.color.light, ""),
        ...cssVars(tokens.radius, "radius-"),
        "--spacing": tokens.spacing.unit,
        "color-scheme": "light",
      },
      ".dark": { ...cssVars(tokens.color.dark, ""), "color-scheme": "dark" },
    });
  },
  {
    theme: {
      extend: {
        colors: Object.fromEntries(COLOR_TOKEN_NAMES.map((name) => [name, `var(--${name})`])),
        fontFamily: {
          sans: [...tokens.typography.fontFamily.sans],
          mono: [...tokens.typography.fontFamily.mono],
        },
      },
    },
  },
);
