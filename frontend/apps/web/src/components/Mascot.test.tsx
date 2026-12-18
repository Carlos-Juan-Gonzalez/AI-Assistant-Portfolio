import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Mascot } from "./Mascot";

describe("Mascot", () => {
  it("is decorative by default and scales from a square viewBox", () => {
    const { container } = render(<Mascot className="size-8" />);
    const svg = container.querySelector("svg");
    expect(svg).toHaveAttribute("aria-hidden", "true");
    expect(svg).toHaveAttribute("viewBox", "0 0 64 64");
    expect(svg).toHaveClass("text-mascot", "size-8");
  });

  it("has an accessible name when titled", () => {
    render(<Mascot title="Assistant mascot" />);
    expect(screen.getByRole("img", { name: "Assistant mascot" })).toBeInTheDocument();
  });
});
