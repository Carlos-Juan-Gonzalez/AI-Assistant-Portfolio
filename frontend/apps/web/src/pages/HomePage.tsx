import { SECTIONS } from "@personal-ai/core";

import { PageShell } from "./PageShell";

export function HomePage() {
  return <PageShell titleKey={SECTIONS.home.titleKey} guideId="page-home" />;
}
