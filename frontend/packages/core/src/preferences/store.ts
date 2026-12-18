import { create, type StoreApi, type UseBoundStore } from "zustand";
import { createJSONStorage, persist, type StateStorage } from "zustand/middleware";

import { isLanguage, type Language } from "../i18n/resources";
import { THEME_PREFERENCES, type ThemePreference } from "./theme";

/**
 * Storage key of the persisted preferences. The web's index.html reads the
 * theme from it before React loads (no theme flash): keep both in sync.
 */
export const PREFERENCES_STORAGE_KEY = "personal-ai:preferences";

export type LayoutSide = "left" | "right";

/** The chat slot always sits on the side opposite to the sidebar. */
export function chatSideFor(sidebarSide: LayoutSide): LayoutSide {
  return sidebarSide === "left" ? "right" : "left";
}

export interface Preferences {
  theme: ThemePreference;
  /** null: follow the browser/device languages. */
  language: Language | null;
  sidebarSide: LayoutSide;
  sidebarCollapsed: boolean;
}

export interface PreferencesState extends Preferences {
  setTheme: (theme: ThemePreference) => void;
  setLanguage: (language: Language | null) => void;
  setSidebarSide: (side: LayoutSide) => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
}

export const DEFAULT_PREFERENCES: Preferences = {
  theme: "system",
  language: null,
  sidebarSide: "left",
  sidebarCollapsed: false,
};

export type PreferencesStore = UseBoundStore<StoreApi<PreferencesState>>;

/** Keeps only valid values from persisted data (it may be stale or edited). */
function sanitize(persisted: unknown): Partial<Preferences> {
  if (typeof persisted !== "object" || persisted === null) return {};
  const data = persisted as Record<string, unknown>;
  const result: Partial<Preferences> = {};
  if ((THEME_PREFERENCES as readonly unknown[]).includes(data.theme))
    result.theme = data.theme as ThemePreference;
  if (data.language === null || isLanguage(data.language)) result.language = data.language;
  if (data.sidebarSide === "left" || data.sidebarSide === "right")
    result.sidebarSide = data.sidebarSide;
  if (typeof data.sidebarCollapsed === "boolean") result.sidebarCollapsed = data.sidebarCollapsed;
  return result;
}

/**
 * User preferences store. The storage is injected so core stays
 * platform-free: localStorage on web, AsyncStorage on mobile.
 */
export function createPreferencesStore(storage: StateStorage): PreferencesStore {
  return create<PreferencesState>()(
    persist(
      (set) => ({
        ...DEFAULT_PREFERENCES,
        setTheme: (theme) => set({ theme }),
        setLanguage: (language) => set({ language }),
        setSidebarSide: (sidebarSide) => set({ sidebarSide }),
        setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
      }),
      {
        name: PREFERENCES_STORAGE_KEY,
        version: 1,
        storage: createJSONStorage(() => storage),
        partialize: ({ theme, language, sidebarSide, sidebarCollapsed }): Preferences => ({
          theme,
          language,
          sidebarSide,
          sidebarCollapsed,
        }),
        merge: (persisted, current) => ({ ...current, ...sanitize(persisted) }),
      },
    ),
  );
}

/** In-memory storage (tests, or platforms without persistent storage). */
export function createMemoryStorage(): StateStorage {
  const items = new Map<string, string>();
  return {
    getItem: (name) => items.get(name) ?? null,
    setItem: (name, value) => void items.set(name, value),
    removeItem: (name) => void items.delete(name),
  };
}

/** Regions of the app layout. */
export type LayoutSlot = "sidebar" | "content" | "chat";

/**
 * Slot order from left to right. Moving the sidebar to the right (and the
 * chat to the left) is a preference, not another layout.
 */
export function layoutSlotOrder(sidebarSide: LayoutSide): readonly LayoutSlot[] {
  return sidebarSide === "left" ? ["sidebar", "content", "chat"] : ["chat", "content", "sidebar"];
}
