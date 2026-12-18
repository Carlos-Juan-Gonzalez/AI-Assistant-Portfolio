import { SECTIONS } from "@personal-ai/core";

import { PageShell } from "./PageShell";

export function EmailsPage() {
  return <PageShell titleKey={SECTIONS.emails.titleKey} guideId="page-emails" />;
}
