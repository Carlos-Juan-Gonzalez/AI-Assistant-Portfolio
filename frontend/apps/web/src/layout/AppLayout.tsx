import { chatSideFor, layoutSlotOrder, type LayoutSlot } from "@personal-ai/core";
import { Fragment, type ReactNode } from "react";
import { Outlet } from "react-router";

import { usePreferences } from "@/app/stores";
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar";

import { AppSidebar } from "./AppSidebar";
import { ChatSlot } from "./ChatSlot";

/**
 * App shell made of three slots: sidebar, content and chat. Their order comes
 * from the sidebarSide preference (default: sidebar left, chat right), so
 * mirroring the layout is a preference, not another layout.
 */
export function AppLayout() {
  const sidebarSide = usePreferences((state) => state.sidebarSide);
  const collapsed = usePreferences((state) => state.sidebarCollapsed);
  const setCollapsed = usePreferences((state) => state.setSidebarCollapsed);

  const slots: Record<LayoutSlot, ReactNode> = {
    sidebar: <AppSidebar side={sidebarSide} />,
    content: (
      <SidebarInset data-layout-slot="content">
        <header className="flex h-12 shrink-0 items-center gap-2 px-3">
          <SidebarTrigger />
        </header>
        <main className="flex flex-1 flex-col">
          <Outlet />
        </main>
      </SidebarInset>
    ),
    chat: <ChatSlot side={chatSideFor(sidebarSide)} />,
  };

  return (
    <SidebarProvider open={!collapsed} onOpenChange={(open) => setCollapsed(!open)}>
      {layoutSlotOrder(sidebarSide).map((slot) => (
        <Fragment key={slot}>{slots[slot]}</Fragment>
      ))}
    </SidebarProvider>
  );
}
