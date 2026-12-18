import { describe, expect, it } from "vitest";

import { resources } from "../i18n/resources";
import {
  buildSectionPath,
  isSectionId,
  navSections,
  SECTION_IDS,
  SECTIONS,
  sectionsForRole,
} from "./registry";

function translate(language: keyof typeof resources, key: string): unknown {
  return key
    .split(".")
    .reduce<unknown>(
      (node, part) => (node as Record<string, unknown> | undefined)?.[part],
      resources[language].translation,
    );
}

describe("section registry", () => {
  it("has unique paths", () => {
    const paths = SECTION_IDS.map((id) => SECTIONS[id].path);
    expect(new Set(paths).size).toBe(paths.length);
  });

  it("has a translated title in every language", () => {
    for (const id of SECTION_IDS) {
      for (const language of Object.keys(resources) as (keyof typeof resources)[]) {
        expect(typeof translate(language, SECTIONS[id].titleKey), `${id} (${language})`).toBe(
          "string",
        );
      }
    }
  });

  it("contains the initial routes", () => {
    expect(SECTION_IDS.map((id) => SECTIONS[id].path)).toEqual([
      "/",
      "/projects",
      "/projects/:id",
      "/experience",
      "/contact",
      "/assistant",
      "/emails",
    ]);
  });

  it("recognises section ids", () => {
    expect(isSectionId("emails")).toBe(true);
    expect(isSectionId("toString")).toBe(false);
    expect(isSectionId(42)).toBe(false);
  });
});

describe("filtering by role", () => {
  it("hides owner sections from visitors and guests", () => {
    for (const role of ["visitor", "guest"] as const) {
      const ids = navSections(role).map((section) => section.id);
      expect(ids).toEqual(["home", "projects", "experience", "contact"]);
      expect(sectionsForRole(role).map((section) => section.id)).not.toContain("emails");
    }
  });

  it("shows everything navigable to the owner, by group", () => {
    expect(navSections("owner").map((section) => section.id)).toEqual([
      "home",
      "projects",
      "experience",
      "contact",
      "assistant",
      "emails",
    ]);
    expect(navSections("owner", "assistant").map((section) => section.id)).toEqual([
      "assistant",
      "emails",
    ]);
  });

  it("never lists detail pages in the navigation", () => {
    expect(navSections("owner").map((section) => section.id)).not.toContain("project");
    expect(sectionsForRole("visitor").map((section) => section.id)).toContain("project");
  });
});

describe("buildSectionPath", () => {
  it("builds static and parametrised paths", () => {
    expect(buildSectionPath("home")).toBe("/");
    expect(buildSectionPath("project", { id: "my project" })).toBe("/projects/my%20project");
  });
});
