import { hasRole, useRole, type Role } from "@personal-ai/core";
import type { ReactNode } from "react";

import { ForbiddenPage } from "@/pages/ForbiddenPage";

/**
 * Shows the page only to roles at or above `minRole`; others get the
 * "forbidden" page at the same URL (so a role change applies at once).
 * This only hides UI: the backend must authorize every request once auth
 * exists. A future login redirect for visitors would go here.
 */
export function RequireRole({ minRole, children }: { minRole: Role; children: ReactNode }) {
  const role = useRole();
  return hasRole(role, minRole) ? children : <ForbiddenPage />;
}
