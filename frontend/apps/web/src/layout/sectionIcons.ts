import type { IconName } from "@personal-ai/core";
import {
  BriefcaseBusiness,
  Folder,
  FolderKanban,
  House,
  Inbox,
  MessagesSquare,
  Send,
  type LucideIcon,
} from "lucide-react";

/** Web icons for the registry's icon names (mobile will map them to lucide-react-native). */
export const sectionIcons: Record<IconName, LucideIcon> = {
  home: House,
  projects: FolderKanban,
  project: Folder,
  experience: BriefcaseBusiness,
  contact: Send,
  assistant: MessagesSquare,
  emails: Inbox,
};
