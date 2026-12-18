import "./types";

export { createI18n } from "./i18n";
export {
  FALLBACK_LANGUAGE,
  isLanguage,
  pickLanguage,
  resources,
  SUPPORTED_LANGUAGES,
  type Language,
  type TranslationKey,
  type TranslationResource,
} from "./resources";

// Apps use i18n through core, so every client shares one i18next/react-i18next
// version and the type-safe keys above.
export { I18nextProvider, Trans, useTranslation } from "react-i18next";
