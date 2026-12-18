import createClient, { type ClientOptions } from "openapi-fetch";

import type { paths } from "./schema";

export type { components, operations, paths } from "./schema";

/** Typed client for the backend REST API (paths and schemas from openapi.json). */
export type ApiClient = ReturnType<typeof createClient<paths>>;

/**
 * Creates the API client. Each app passes its base URL (VITE_API_URL on web).
 * Never put credentials in options at build time: VITE_* values are public.
 */
export function createApiClient(
  baseUrl: string,
  options: Omit<ClientOptions, "baseUrl"> = {},
): ApiClient {
  return createClient<paths>({ ...options, baseUrl });
}
