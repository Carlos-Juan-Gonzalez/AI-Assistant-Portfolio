import { useSession, type Role } from "@personal-ai/core";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter } from "react-router";
import { RouterProvider } from "react-router/dom";

import { AppProviders } from "@/app/AppProviders";
import { buildRoutes } from "@/app/routes";

/** Renders the real app (providers, layout, registry routes) at a URL. */
export function renderApp(path = "/", { role = "visitor" }: { role?: Role } = {}) {
  useSession.setState({ role });
  const router = createMemoryRouter(buildRoutes(), { initialEntries: [path] });
  const user = userEvent.setup();
  render(
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return { router, user };
}
