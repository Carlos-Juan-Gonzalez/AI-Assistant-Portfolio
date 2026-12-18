import { resolveTheme, type ResolvedTheme } from "@personal-ai/core";
import { useEffect } from "react";

import { usePreferences } from "./stores";

const DARK_QUERY = "(prefers-color-scheme: dark)";

/** Same effect as the inline script in index.html, which runs before the first paint. */
export function applyTheme(theme: ResolvedTheme): void {
  const root = document.documentElement;
  root.classList.toggle("dark", theme === "dark");
  root.style.colorScheme = theme;
}

/** Applies the theme preference and, for "system", follows prefers-color-scheme changes. */
export function useApplyTheme(): void {
  const preference = usePreferences((state) => state.theme);
  useEffect(() => {
    const media = window.matchMedia(DARK_QUERY);
    const update = () => applyTheme(resolveTheme(preference, media.matches));
    update();
    if (preference !== "system") return;
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [preference]);
}
