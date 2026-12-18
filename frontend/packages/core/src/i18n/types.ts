import type { TranslationResource } from "./resources";

// Type-safe keys for t() and useTranslation() in every app.
declare module "i18next" {
  interface CustomTypeOptions {
    defaultNS: "translation";
    resources: { translation: TranslationResource };
  }
}
