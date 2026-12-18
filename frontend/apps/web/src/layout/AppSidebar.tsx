import {
  navSections,
  SECTION_GROUPS,
  useRole,
  useTranslation,
  type LayoutSide,
  type Section,
} from "@personal-ai/core";
import { Link, matchPath, NavLink, useLocation } from "react-router";

import { Mascot } from "@/components/Mascot";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  useSidebar,
} from "@/components/ui/sidebar";

import { sectionIcons } from "./sectionIcons";
import { SettingsMenu } from "./SettingsMenu";

/** A section stays highlighted on its sub-routes (/projects/42 -> Projects). */
function isActive(section: Section, pathname: string): boolean {
  return matchPath({ path: section.path, end: section.path === "/" }, pathname) !== null;
}

/**
 * Collapsible sidebar (icons only when collapsed, overlay on small screens).
 * Entries come from the section registry, filtered by role.
 */
export function AppSidebar({ side }: { side: LayoutSide }) {
  const { t } = useTranslation();
  const role = useRole();
  const { pathname } = useLocation();
  const { isMobile, setOpenMobile } = useSidebar();
  const closeOnMobile = () => {
    if (isMobile) setOpenMobile(false);
  };

  return (
    <Sidebar side={side} collapsible="icon" data-layout-slot="sidebar">
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton asChild size="lg" tooltip={t("app.name")}>
              <Link to="/" onClick={closeOnMobile}>
                <Mascot className="size-8 shrink-0" />
                <span className="font-semibold">{t("app.name")}</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent>
        <nav aria-label={t("nav.label")}>
          {SECTION_GROUPS.map((group) => {
            const sections = navSections(role, group);
            if (sections.length === 0) return null;
            return (
              <SidebarGroup key={group}>
                <SidebarGroupLabel>{t(`nav.groups.${group}`)}</SidebarGroupLabel>
                <SidebarGroupContent>
                  <SidebarMenu>
                    {sections.map((section) => {
                      const Icon = sectionIcons[section.icon];
                      const title = t(section.titleKey);
                      return (
                        <SidebarMenuItem key={section.id}>
                          <SidebarMenuButton
                            asChild
                            isActive={isActive(section, pathname)}
                            tooltip={title}
                          >
                            <NavLink
                              to={section.path}
                              end={section.path === "/"}
                              data-guide={`nav-${section.id}`}
                              onClick={closeOnMobile}
                            >
                              <Icon />
                              <span>{title}</span>
                            </NavLink>
                          </SidebarMenuButton>
                        </SidebarMenuItem>
                      );
                    })}
                  </SidebarMenu>
                </SidebarGroupContent>
              </SidebarGroup>
            );
          })}
        </nav>
      </SidebarContent>

      <SidebarFooter>
        <SettingsMenu />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  );
}
