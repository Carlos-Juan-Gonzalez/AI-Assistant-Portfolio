import "@testing-library/jest-dom/vitest";

import { DEFAULT_PREFERENCES, DEFAULT_ROLE, useSession } from "@personal-ai/core";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

import { i18n } from "@/app/i18n";
import { usePreferences } from "@/app/stores";

import { media } from "./media";

// jsdom has no matchMedia.
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string): MediaQueryList => ({
    matches: query.includes("prefers-color-scheme: dark")
      ? media.prefersDark
      : query.includes("max-width")
        ? media.mobile
        : false,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  }),
});

// jsdom has no ResizeObserver (Radix measures popovers with it).
class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
globalThis.ResizeObserver ??= ResizeObserverStub;

afterEach(async () => {
  cleanup();
  localStorage.clear();
  media.prefersDark = false;
  media.mobile = false;
  useSession.setState({ role: DEFAULT_ROLE });
  usePreferences.setState(DEFAULT_PREFERENCES);
  await i18n.changeLanguage("en");
});
