import { describe, expect, it } from "vitest";

import { hasRole, ROLES } from "./roles";
import { DEFAULT_ROLE, useSession } from "./session";

describe("hasRole", () => {
  it("orders roles visitor < guest < owner", () => {
    expect(hasRole("visitor", "visitor")).toBe(true);
    expect(hasRole("visitor", "guest")).toBe(false);
    expect(hasRole("guest", "visitor")).toBe(true);
    expect(hasRole("guest", "owner")).toBe(false);
    for (const role of ROLES) expect(hasRole("owner", role)).toBe(true);
  });
});

describe("useSession", () => {
  it("starts as visitor and switches role", () => {
    expect(useSession.getState().role).toBe(DEFAULT_ROLE);
    expect(DEFAULT_ROLE).toBe("visitor");
    useSession.getState().setRole("owner");
    expect(useSession.getState().role).toBe("owner");
    useSession.getState().setRole(DEFAULT_ROLE);
  });
});
