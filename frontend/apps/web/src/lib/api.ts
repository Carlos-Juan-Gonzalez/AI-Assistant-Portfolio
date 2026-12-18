import { createApiClient } from "@personal-ai/api-client";

/**
 * Typed backend client, ready for TanStack Query hooks (none exist yet).
 * VITE_API_URL is public: credentials will never come from it.
 */
export const api = createApiClient(import.meta.env.VITE_API_URL);
