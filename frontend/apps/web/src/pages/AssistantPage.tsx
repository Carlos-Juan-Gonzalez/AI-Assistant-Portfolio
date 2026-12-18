import { SECTIONS } from "@personal-ai/core";

import { PageShell } from "./PageShell";

export function AssistantPage() {
  return <PageShell titleKey={SECTIONS.assistant.titleKey} guideId="page-assistant" />;
}
