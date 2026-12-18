import { describe, expect, it } from "vitest";

import {
  chatSideFor,
  createMemoryStorage,
  createPreferencesStore,
  DEFAULT_PREFERENCES,
  layoutSlotOrder,
  PREFERENCES_STORAGE_KEY,
} from "./store";
import { resolveTheme } from "./theme";

describe("resolveTheme", () => {
  it("follows the system for 'system'", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
  });

  it("uses the explicit choice otherwise", () => {
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });
});

describe("layout sides", () => {
  it("puts the chat opposite to the sidebar", () => {
    expect(chatSideFor("left")).toBe("right");
    expect(chatSideFor("right")).toBe("left");
  });
});

describe("preferences store", () => {
  it("starts with the defaults: system theme, browser language, sidebar on the left", () => {
    const store = createPreferencesStore(createMemoryStorage());
    expect(store.getState()).toMatchObject(DEFAULT_PREFERENCES);
    expect(DEFAULT_PREFERENCES).toEqual({
      theme: "system",
      language: null,
      sidebarSide: "left",
      sidebarCollapsed: false,
    });
  });

  it("persists choices and restores them in a new store", () => {
    const storage = createMemoryStorage();
    const store = createPreferencesStore(storage);
    store.getState().setTheme("dark");
    store.getState().setLanguage("es");
    store.getState().setSidebarSide("right");

    const persisted = JSON.parse(String(storage.getItem(PREFERENCES_STORAGE_KEY)));
    expect(persisted.state).toEqual({
      theme: "dark",
      language: "es",
      sidebarSide: "right",
      sidebarCollapsed: false,
    });

    const restored = createPreferencesStore(storage);
    expect(restored.getState()).toMatchObject({
      theme: "dark",
      language: "es",
      sidebarSide: "right",
    });
  });

  it("ignores invalid persisted values", () => {
    const storage = createMemoryStorage();
    void storage.setItem(
      PREFERENCES_STORAGE_KEY,
      JSON.stringify({ state: { theme: "neon", language: "fr", sidebarSide: "top" }, version: 1 }),
    );
    expect(createPreferencesStore(storage).getState()).toMatchObject(DEFAULT_PREFERENCES);
  });
});

describe("layoutSlotOrder", () => {
  it("mirrors the slots when the sidebar moves to the right", () => {
    expect(layoutSlotOrder("left")).toEqual(["sidebar", "content", "chat"]);
    expect(layoutSlotOrder("right")).toEqual(["chat", "content", "sidebar"]);
  });
});
