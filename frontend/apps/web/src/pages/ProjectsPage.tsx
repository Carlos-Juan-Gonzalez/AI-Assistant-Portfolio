import { SECTIONS } from "@personal-ai/core";

import { PageShell } from "./PageShell";

export function ProjectsPage() {
  return <PageShell titleKey={SECTIONS.projects.titleKey} guideId="page-projects" />;
}
