import { createPreferencesStore } from "@personal-ai/core";

/** Theme, language and layout preferences, persisted in localStorage. */
export const usePreferences = createPreferencesStore(window.localStorage);
