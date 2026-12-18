import { SECTION_IDS, SECTIONS } from "@personal-ai/core";
import type { RouteObject } from "react-router";

import { AppLayout } from "@/layout/AppLayout";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { sectionPages } from "@/pages/sectionPages";
import { RequireRole } from "@/routing/RequireRole";

export interface SectionRouteHandle {
  sectionId: (typeof SECTION_IDS)[number];
}

/** Routes come from the section registry: no path is written by hand here. */
export function buildRoutes(): RouteObject[] {
  return [
    {
      element: <AppLayout />,
      children: [
        ...SECTION_IDS.map((id): RouteObject => {
          const { path, minRole } = SECTIONS[id];
          const Page = sectionPages[id];
          return {
            path,
            handle: { sectionId: id } satisfies SectionRouteHandle,
            element: (
              <RequireRole minRole={minRole}>
                <Page />
              </RequireRole>
            ),
          };
        }),
        { path: "*", element: <NotFoundPage /> },
      ],
    },
  ];
}
