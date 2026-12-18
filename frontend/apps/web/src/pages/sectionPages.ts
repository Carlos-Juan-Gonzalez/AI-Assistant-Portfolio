import type { SectionId } from "@personal-ai/core";
import type { ComponentType } from "react";

import { AssistantPage } from "./AssistantPage";
import { ContactPage } from "./ContactPage";
import { EmailsPage } from "./EmailsPage";
import { ExperiencePage } from "./ExperiencePage";
import { HomePage } from "./HomePage";
import { ProjectPage } from "./ProjectPage";
import { ProjectsPage } from "./ProjectsPage";

/** One page per registry section: adding a section without its page does not compile. */
export const sectionPages: Record<SectionId, ComponentType> = {
  home: HomePage,
  projects: ProjectsPage,
  project: ProjectPage,
  experience: ExperiencePage,
  contact: ContactPage,
  assistant: AssistantPage,
  emails: EmailsPage,
};
