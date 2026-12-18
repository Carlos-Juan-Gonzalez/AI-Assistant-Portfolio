import { SECTIONS } from "@personal-ai/core";

import { PageShell } from "./PageShell";

export function ContactPage() {
  return <PageShell titleKey={SECTIONS.contact.titleKey} guideId="page-contact" />;
}
