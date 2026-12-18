import { COLOR_TOKEN_NAMES, colorTokens } from "@personal-ai/tokens";
import { describe, expect, it } from "vitest";

describe("design tokens", () => {
  it("define every colour for both themes", () => {
    expect(Object.keys(colorTokens.dark).sort()).toEqual([...COLOR_TOKEN_NAMES].sort());
    for (const name of COLOR_TOKEN_NAMES) {
      expect(colorTokens.light[name], name).toMatch(/^oklch\(/);
      expect(colorTokens.dark[name], name).toMatch(/^oklch\(/);
    }
  });
});
