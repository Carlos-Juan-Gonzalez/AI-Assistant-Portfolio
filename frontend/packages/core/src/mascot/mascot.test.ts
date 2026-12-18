import { describe, expect, it } from "vitest";

import { MASCOT_VIEWBOX, mascotSvgMarkup } from "./index";

describe("mascot", () => {
  it("has a square viewBox", () => {
    const [, , width, height] = MASCOT_VIEWBOX.split(" ").map(Number);
    expect(width).toBe(height);
  });

  it("renders standalone markup with an optional dark scheme", () => {
    const light = { body: "orange", face: "black" };
    expect(mascotSvgMarkup({ light })).not.toContain("prefers-color-scheme");
    const markup = mascotSvgMarkup({ light, dark: { body: "gold", face: "white" } });
    expect(markup).toMatch(/^<svg xmlns="http:\/\/www.w3.org\/2000\/svg"/);
    expect(markup).toContain("prefers-color-scheme: dark");
    expect(markup).toContain("gold");
  });
});
