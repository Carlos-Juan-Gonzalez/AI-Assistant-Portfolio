import { hasRole, type Role } from "../auth/roles";
import type { TranslationKey } from "../i18n/resources";

/**
 * Icon identifiers, mapped to real icons by each app (lucide-react on web,
 * lucide-react-native on mobile). core never imports an icon library.
 */
export type IconName =
  "home" | "projects" | "project" | "experience" | "contact" | "assistant" | "emails";

export type SectionGroup = "portfolio" | "assistant";

export interface SectionDefinition {
  /** React Router path pattern; ":name" segments are params. */
  readonly path: string;
  readonly titleKey: TranslationKey;
  readonly icon: IconName;
  /** Lowest role that sees the section (navigation and route guard). */
  readonly minRole: Role;
  /** Listed in the sidebar (detail pages such as a single project are not). */
  readonly inNav: boolean;
  readonly group: SectionGroup;
}

/**
 * Closed list of navigable destinations: the single source for the routes,
 * the sidebar and, in the future, the chat's allowed `navigate` targets.
 * Order here is the navigation order.
 */
export const SECTIONS = {
  home: {
    path: "/",
    titleKey: "nav.home",
    icon: "home",
    minRole: "visitor",
    inNav: true,
    group: "portfolio",
  },
  projects: {
    path: "/projects",
    titleKey: "nav.projects",
    icon: "projects",
    minRole: "visitor",
    inNav: true,
    group: "portfolio",
  },
  project: {
    path: "/projects/:id",
    titleKey: "nav.project",
    icon: "project",
    minRole: "visitor",
    inNav: false,
    group: "portfolio",
  },
  experience: {
    path: "/experience",
    titleKey: "nav.experience",
    icon: "experience",
    minRole: "visitor",
    inNav: true,
    group: "portfolio",
  },
  contact: {
    path: "/contact",
    titleKey: "nav.contact",
    icon: "contact",
    minRole: "visitor",
    inNav: true,
    group: "portfolio",
  },
  assistant: {
    path: "/assistant",
    titleKey: "nav.assistant",
    icon: "assistant",
    minRole: "owner",
    inNav: true,
    group: "assistant",
  },
  emails: {
    path: "/emails",
    titleKey: "nav.emails",
    icon: "emails",
    minRole: "owner",
    inNav: true,
    group: "assistant",
  },
} as const satisfies Record<string, SectionDefinition>;

export type SectionId = keyof typeof SECTIONS;

export const SECTION_IDS = Object.keys(SECTIONS) as SectionId[];

export const SECTION_GROUPS: readonly SectionGroup[] = ["portfolio", "assistant"];

export interface Section extends SectionDefinition {
  readonly id: SectionId;
}

export function getSection(id: SectionId): Section {
  return { id, ...SECTIONS[id] };
}

export function isSectionId(value: unknown): value is SectionId {
  return typeof value === "string" && Object.hasOwn(SECTIONS, value);
}

/** Sections the role may open (routes still exist for the rest: they show "forbidden"). */
export function sectionsForRole(role: Role): Section[] {
  return SECTION_IDS.map(getSection).filter((section) => hasRole(role, section.minRole));
}

/** Sidebar entries for the role, in registry order. */
export function navSections(role: Role, group?: SectionGroup): Section[] {
  return sectionsForRole(role).filter(
    (section) => section.inNav && (group === undefined || section.group === group),
  );
}

type PathParamNames<P extends string> = P extends `${string}:${infer Name}/${infer Rest}`
  ? Name | PathParamNames<`/${Rest}`>
  : P extends `${string}:${infer Name}`
    ? Name
    : never;

/** Params required by a section's path, e.g. { id: string } for "project". */
export type SectionParams<Id extends SectionId> = Record<
  PathParamNames<(typeof SECTIONS)[Id]["path"]>,
  string
>;

/** Concrete URL of a section, e.g. buildSectionPath("project", { id: "42" }) -> "/projects/42". */
export function buildSectionPath<Id extends SectionId>(
  id: Id,
  ...[params]: PathParamNames<(typeof SECTIONS)[Id]["path"]> extends never
    ? []
    : [SectionParams<Id>]
): string {
  const values: Record<string, string> = params ?? {};
  return SECTIONS[id].path.replace(/:([A-Za-z0-9_]+)/g, (_, name: string) => {
    const value = values[name];
    if (value === undefined) throw new Error(`Missing path param "${name}" for section "${id}"`);
    return encodeURIComponent(value);
  });
}
