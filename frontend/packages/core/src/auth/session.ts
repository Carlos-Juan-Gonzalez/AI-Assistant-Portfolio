import { create } from "zustand";

import type { Role } from "./roles";

/**
 * Minimal client session. There is no auth yet: the role defaults to
 * "visitor" and only changes through setRole (a development switch).
 * When auth exists, this store will be filled from the backend session;
 * no tokens or credentials will ever be kept here.
 */
export interface SessionState {
  role: Role;
  setRole: (role: Role) => void;
}

export const DEFAULT_ROLE: Role = "visitor";

export const useSession = create<SessionState>()((set) => ({
  role: DEFAULT_ROLE,
  setRole: (role) => set({ role }),
}));

/** Current role (re-renders only when it changes). */
export function useRole(): Role {
  return useSession((state) => state.role);
}
