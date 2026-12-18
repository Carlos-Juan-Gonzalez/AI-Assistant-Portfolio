import {
  isLanguage,
  ROLES,
  SUPPORTED_LANGUAGES,
  THEME_PREFERENCES,
  useSession,
  useTranslation,
  type Role,
  type ThemePreference,
} from "@personal-ai/core";
import { Settings } from "lucide-react";

import { usePreferences } from "@/app/stores";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";

const isTheme = (value: string): value is ThemePreference =>
  (THEME_PREFERENCES as readonly string[]).includes(value);
const isRole = (value: string): value is Role => (ROLES as readonly string[]).includes(value);

/** Page settings at the bottom of the sidebar: theme, language and (dev only) role. */
export function SettingsMenu() {
  const { t, i18n } = useTranslation();
  const { isMobile, side } = useSidebarSide();
  const theme = usePreferences((state) => state.theme);
  const setTheme = usePreferences((state) => state.setTheme);
  const setLanguage = usePreferences((state) => state.setLanguage);
  const role = useSession((state) => state.role);
  const setRole = useSession((state) => state.setRole);

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton tooltip={t("settings.title")} data-guide="settings">
              <Settings />
              <span>{t("settings.title")}</span>
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent side={isMobile ? "top" : side} align="end" className="min-w-56">
            <DropdownMenuLabel>{t("settings.theme")}</DropdownMenuLabel>
            <DropdownMenuRadioGroup
              value={theme}
              onValueChange={(value) => isTheme(value) && setTheme(value)}
            >
              {THEME_PREFERENCES.map((option) => (
                <DropdownMenuRadioItem key={option} value={option}>
                  {t(`theme.${option}`)}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>

            <DropdownMenuSeparator />
            <DropdownMenuLabel>{t("settings.language")}</DropdownMenuLabel>
            <DropdownMenuRadioGroup
              value={i18n.resolvedLanguage ?? i18n.language}
              onValueChange={(value) => isLanguage(value) && setLanguage(value)}
            >
              {SUPPORTED_LANGUAGES.map((language) => (
                <DropdownMenuRadioItem key={language} value={language} lang={language}>
                  {t(`language.${language}`)}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>

            {import.meta.env.DEV ? (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuLabel>{t("settings.role")}</DropdownMenuLabel>
                <DropdownMenuRadioGroup
                  value={role}
                  onValueChange={(value) => isRole(value) && setRole(value)}
                >
                  {ROLES.map((option) => (
                    <DropdownMenuRadioItem key={option} value={option}>
                      {t(`role.${option}`)}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}

/** The menu opens towards the content: right of a left sidebar, left of a right one. */
function useSidebarSide(): { isMobile: boolean; side: "left" | "right" } {
  const { isMobile } = useSidebar();
  const sidebarSide = usePreferences((state) => state.sidebarSide);
  return { isMobile, side: sidebarSide === "left" ? "right" : "left" };
}
