import { useTranslation, type GuideAnchorId, type TranslationKey } from "@personal-ai/core";
import { useEffect, type ReactNode } from "react";

interface PageShellProps {
  titleKey: TranslationKey;
  /** data-guide anchor of the page (see the guide anchor convention). */
  guideId: GuideAnchorId;
  children?: ReactNode;
}

/** Common page structure: translated <h1> and document title. Pages have no content yet. */
export function PageShell({ titleKey, guideId, children }: PageShellProps) {
  const { t } = useTranslation();
  const title = t(titleKey);
  const appName = t("app.name");

  useEffect(() => {
    document.title = `${title} · ${appName}`;
  }, [title, appName]);

  return (
    <section
      data-guide={guideId}
      className="mx-auto flex w-full max-w-4xl flex-col gap-6 px-6 py-10"
    >
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      {children}
    </section>
  );
}
