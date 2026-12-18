import { I18nextProvider } from "@personal-ai/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { i18n, useSyncLanguage } from "./i18n";
import { useApplyTheme } from "./theme";

/** Server data cache. No queries exist yet: only the provider is configured. */
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 30_000, retry: 1, refetchOnWindowFocus: false },
  },
});

export function AppProviders({ children }: { children: ReactNode }) {
  useApplyTheme();
  useSyncLanguage();
  return (
    <QueryClientProvider client={queryClient}>
      <I18nextProvider i18n={i18n}>{children}</I18nextProvider>
    </QueryClientProvider>
  );
}
