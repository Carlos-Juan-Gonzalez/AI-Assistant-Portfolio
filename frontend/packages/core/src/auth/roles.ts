/**
 * Access levels of the web. The frontend only hides or shows things by role:
 * real authorization belongs to the backend once auth exists.
 */
export const ROLES = ["visitor", "guest", "owner"] as const;
export type Role = (typeof ROLES)[number];

const ROLE_RANK: Record<Role, number> = { visitor: 0, guest: 1, owner: 2 };

/** True when `role` is at least `required` (visitor < guest < owner). */
export function hasRole(role: Role, required: Role): boolean {
  return ROLE_RANK[role] >= ROLE_RANK[required];
}
