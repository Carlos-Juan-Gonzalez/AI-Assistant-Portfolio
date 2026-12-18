import { describe, expect, it } from "vitest";

import { createI18n } from "./i18n";
import { pickLanguage, resources } from "./resources";

function keys(node: object, prefix = ""): string[] {
  return Object.entries(node).flatMap(([key, value]) =>
    typeof value === "object" && value !== null
      ? keys(value as object, `${prefix}${key}.`)
      : [`${prefix}${key}`],
  );
}

describe("locales", () => {
  it("es and en have exactly the same keys", () => {
    expect(keys(resources.en.translation).sort()).toEqual(keys(resources.es.translation).sort());
  });

  it("have no empty texts", () => {
    for (const { translation } of Object.values(resources)) {
      for (const key of keys(translation)) {
        const value = key
          .split(".")
          .reduce<unknown>((node, part) => (node as Record<string, unknown>)[part], translation);
        expect(value, key).not.toBe("");
      }
    }
  });
});

describe("pickLanguage", () => {
  it("matches the base language of the first supported tag", () => {
    expect(pickLanguage(["es-ES", "en-US"])).toBe("es");
    expect(pickLanguage(["fr-FR", "en-GB", "es"])).toBe("en");
  });

  it("falls back to English", () => {
    expect(pickLanguage(["fr", "de"])).toBe("en");
    expect(pickLanguage([])).toBe("en");
  });
});

describe("createI18n", () => {
  it("translates synchronously and switches language", async () => {
    const i18n = createI18n("es");
    expect(i18n.t("nav.projects")).toBe("Proyectos");
    await i18n.changeLanguage("en");
    expect(i18n.t("nav.projects")).toBe("Projects");
  });
});
