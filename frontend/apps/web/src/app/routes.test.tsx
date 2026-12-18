import { act, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderApp } from "@/test/renderApp";

const heading = (name: string) => screen.findByRole("heading", { level: 1, name });

describe("routes from the section registry", () => {
  it.each([
    ["/", "Home"],
    ["/projects", "Projects"],
    ["/projects/42", "Project"],
    ["/experience", "Experience"],
    ["/contact", "Contact"],
  ])("deep link %s renders its page", async (path, title) => {
    renderApp(path);
    expect(await heading(title)).toBeInTheDocument();
    expect(document.title).toBe(`${title} · Personal AI`);
  });

  it("renders the 404 page for unknown paths", async () => {
    renderApp("/does/not/exist");
    expect(await heading("Page not found")).toBeInTheDocument();
  });

  it("supports back and forward navigation", async () => {
    const { router } = renderApp("/");
    await heading("Home");
    await act(() => router.navigate("/projects"));
    expect(await heading("Projects")).toBeInTheDocument();
    await act(() => router.navigate(-1));
    expect(await heading("Home")).toBeInTheDocument();
    await act(() => router.navigate(1));
    expect(await heading("Projects")).toBeInTheDocument();
  });

  it("navigates from the sidebar", async () => {
    const { router, user } = renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Navigation" });
    await user.click(within(nav).getByRole("link", { name: "Experience" }));
    expect(router.state.location.pathname).toBe("/experience");
    expect(await heading("Experience")).toBeInTheDocument();
  });
});

describe("role guard", () => {
  it.each(["/assistant", "/emails"])("hides %s from visitors and guests", async (path) => {
    renderApp(path);
    expect(await heading("Access not authorized")).toBeInTheDocument();
  });

  it("hides owner sections from guests", async () => {
    renderApp("/emails", { role: "guest" });
    expect(await heading("Access not authorized")).toBeInTheDocument();
  });

  it.each([
    ["/assistant", "Assistant"],
    ["/emails", "Emails"],
  ])("shows %s to the owner", async (path, title) => {
    renderApp(path, { role: "owner" });
    expect(await heading(title)).toBeInTheDocument();
  });
});
