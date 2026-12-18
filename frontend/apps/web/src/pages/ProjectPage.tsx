import { SECTIONS } from "@personal-ai/core";

import { PageShell } from "./PageShell";

export function ProjectPage() {
  return <PageShell titleKey={SECTIONS.project.titleKey} guideId="page-project" />;
}
