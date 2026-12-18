import { createI18n, pickLanguage, type Language } from "@personal-ai/core";
import { useEffect } from "react";

import { usePreferences } from "./stores";

export function browserLanguage(): Language {
  return pickLanguage(navigator.languages.length > 0 ? navigator.languages : [navigator.language]);
}

/** The user's manual choice, or the browser's languages when there is none. */
function preferredLanguage(choice: Language | null): Language {
  return choice ?? browserLanguage();
}

export const i18n = createI18n(preferredLanguage(usePreferences.getState().language));

/** Keeps i18next and <html lang> in sync with the language preference. */
export function useSyncLanguage(): void {
  const choice = usePreferences((state) => state.language);
  useEffect(() => {
    const language = preferredLanguage(choice);
    document.documentElement.lang = language;
    if (i18n.language !== language) void i18n.changeLanguage(language);
  }, [choice]);
}
