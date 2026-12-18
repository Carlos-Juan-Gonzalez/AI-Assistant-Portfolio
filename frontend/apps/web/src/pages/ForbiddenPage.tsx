import { buildSectionPath, SECTIONS, useTranslation } from "@personal-ai/core";
import { Link } from "react-router";

import { PageShell } from "./PageShell";

export function ForbiddenPage() {
  const { t } = useTranslation();
  return (
    <PageShell titleKey="pages.forbidden" guideId="page-forbidden">
      <Link to={buildSectionPath("home")} className="text-sm underline underline-offset-4">
        {t(SECTIONS.home.titleKey)}
      </Link>
    </PageShell>
  );
}
