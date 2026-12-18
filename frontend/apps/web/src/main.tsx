import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter } from "react-router";
import { RouterProvider } from "react-router/dom";

import { AppProviders } from "./app/AppProviders";
import { buildRoutes } from "./app/routes";
import "./index.css";
import { setMascotFavicon } from "./lib/favicon";

const router = createBrowserRouter(buildRoutes());
setMascotFavicon();

const container = document.getElementById("root");
if (!container) throw new Error("#root element not found in index.html");

createRoot(container).render(
  <StrictMode>
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>
  </StrictMode>,
);
