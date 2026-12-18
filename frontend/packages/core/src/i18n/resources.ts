import en from "./locales/en.json";
import es from "./locales/es.json";

export const SUPPORTED_LANGUAGES = ["es", "en"] as const;
export type Language = (typeof SUPPORTED_LANGUAGES)[number];

/** Used when none of the user's preferred languages is supported. */
export const FALLBACK_LANGUAGE: Language = "en";

/** Spanish is the reference locale: every other locale must have the same keys. */
export type TranslationResource = typeof es;

export const resources = {
  es: { translation: es },
  en: { translation: en satisfies TranslationResource },
} as const;

type Leaves<T, Prefix extends string = ""> = {
  [K in keyof T & string]: T[K] extends string ? `${Prefix}${K}` : Leaves<T[K], `${Prefix}${K}.`>;
}[keyof T & string];

/** Every translation key, e.g. "nav.projects". */
export type TranslationKey = Leaves<TranslationResource>;

export function isLanguage(value: unknown): value is Language {
  return typeof value === "string" && (SUPPORTED_LANGUAGES as readonly string[]).includes(value);
}

/**
 * First supported language among the user's preferences (BCP 47 tags such as
 * "es-ES"), compared by base language. The web passes navigator.languages;
 * mobile will pass the device locales.
 */
export function pickLanguage(candidates: readonly string[]): Language {
  for (const tag of candidates) {
    const base = tag.toLowerCase().split("-")[0];
    if (isLanguage(base)) return base;
  }
  return FALLBACK_LANGUAGE;
}
