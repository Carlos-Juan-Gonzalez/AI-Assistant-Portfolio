import { PREFERENCES_STORAGE_KEY, useSession } from "@personal-ai/core";
import { act, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { usePreferences } from "@/app/stores";
import { media } from "@/test/media";
import { renderApp } from "@/test/renderApp";

import indexHtml from "../../index.html?raw";

const navLinks = async () => {
  const nav = await screen.findByRole("navigation", { name: "Navigation" });
  return within(nav)
    .getAllByRole("link")
    .map((link) => link.textContent);
};

describe("sidebar navigation", () => {
  it("lists only portfolio sections for visitors", async () => {
    renderApp("/");
    expect(await navLinks()).toEqual(["Home", "Projects", "Experience", "Contact"]);
  });

  it("adds the assistant sections for the owner", async () => {
    renderApp("/", { role: "owner" });
    expect(await navLinks()).toEqual([
      "Home",
      "Projects",
      "Experience",
      "Contact",
      "Assistant",
      "Emails",
    ]);
  });

  it("updates when the role changes", async () => {
    renderApp("/emails");
    await screen.findByRole("heading", { name: "Access not authorized" });
    act(() => useSession.getState().setRole("owner"));
    expect(await screen.findByRole("heading", { level: 1, name: "Emails" })).toBeInTheDocument();
    expect(await navLinks()).toContain("Emails");
  });

  it("collapses and remembers it in the preferences", async () => {
    const { user } = renderApp("/");
    const triggers = await screen.findAllByRole("button", { name: "Toggle sidebar" });
    await user.click(triggers[0] as HTMLElement);
    expect(usePreferences.getState().sidebarCollapsed).toBe(true);
    const saved = JSON.parse(localStorage.getItem(PREFERENCES_STORAGE_KEY) ?? "{}");
    expect(saved.state.sidebarCollapsed).toBe(true);
  });
});

describe("layout slots", () => {
  const slotOrder = () =>
    Array.from(document.querySelectorAll("[data-layout-slot]")).map((element) =>
      element.getAttribute("data-layout-slot"),
    );

  it("places sidebar, content and chat from left to right by default", async () => {
    renderApp("/");
    await screen.findByRole("heading", { level: 1, name: "Home" });
    expect(slotOrder()).toEqual(["sidebar", "content", "chat"]);
    expect(document.querySelector('[data-layout-slot="chat"]')).toBeEmptyDOMElement();
  });

  it("mirrors the slots when the sidebar preference is right", async () => {
    usePreferences.getState().setSidebarSide("right");
    renderApp("/");
    await screen.findByRole("heading", { level: 1, name: "Home" });
    expect(slotOrder()).toEqual(["chat", "content", "sidebar"]);
  });
});

describe("theme", () => {
  it("follows prefers-color-scheme by default", async () => {
    media.prefersDark = true;
    renderApp("/");
    await screen.findByRole("heading", { level: 1, name: "Home" });
    expect(document.documentElement).toHaveClass("dark");
  });

  it("applies and persists the user's choice", async () => {
    media.prefersDark = true;
    renderApp("/");
    await screen.findByRole("heading", { level: 1, name: "Home" });
    act(() => usePreferences.getState().setTheme("light"));
    expect(document.documentElement).not.toHaveClass("dark");
    expect(document.documentElement.style.colorScheme).toBe("light");
    const saved = JSON.parse(localStorage.getItem(PREFERENCES_STORAGE_KEY) ?? "{}");
    expect(saved.state.theme).toBe("light");
  });

  it("is applied before React by index.html, reading the same storage key", () => {
    expect(indexHtml).toContain(`localStorage.getItem("${PREFERENCES_STORAGE_KEY}")`);
  });
});

describe("language", () => {
  it("uses the browser language and switches manually", async () => {
    renderApp("/projects");
    expect(await screen.findByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument();
    act(() => usePreferences.getState().setLanguage("es"));
    expect(await screen.findByRole("heading", { level: 1, name: "Proyectos" })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("es");
  });
});

describe("settings menu", () => {
  it("changes the theme and the language", async () => {
    const { user } = renderApp("/");
    await user.click(await screen.findByRole("button", { name: "Settings" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "Dark" }));
    expect(usePreferences.getState().theme).toBe("dark");
    expect(document.documentElement).toHaveClass("dark");

    await user.click(screen.getByRole("button", { name: "Settings" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "Español" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Inicio" })).toBeInTheDocument();
  });
});
