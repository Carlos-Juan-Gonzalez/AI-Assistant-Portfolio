import i18next, { type i18n } from "i18next";
import { initReactI18next } from "react-i18next";

import { FALLBACK_LANGUAGE, resources, SUPPORTED_LANGUAGES, type Language } from "./resources";

/**
 * Creates and initialises an i18next instance with the bundled locales.
 * Resources are bundled, so initialisation is synchronous.
 */
export function createI18n(language: Language): i18n {
  const instance = i18next.createInstance();
  void instance.use(initReactI18next).init({
    resources,
    lng: language,
    fallbackLng: FALLBACK_LANGUAGE,
    supportedLngs: SUPPORTED_LANGUAGES,
    interpolation: { escapeValue: false }, // React already escapes
    initAsync: false,
    returnNull: false,
  });
  return instance;
}
