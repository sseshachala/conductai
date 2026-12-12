"use client"

import { EnableGuardButton } from "./nav-items"
import { GroupedNav } from "./GroupedNav"
import { SidebarCoreItem } from "./SidebarCoreItem"
import type { AppShellState } from "./useAppShellState"

export function SidebarNav({ shell, getToken }: { shell: AppShellState; getToken: (() => Promise<string | null>) | null }) {
  const { pathname, collapsed, activeWorkspace, canSeeGuard, userRole, canSeeProjects } = shell
  return (
    <GroupedNav
      pathname={pathname}
      collapsed={collapsed}
      role={userRole}
      guardEnabled={canSeeGuard}
      canSeeProjects={canSeeProjects}
      renderCore={id => <SidebarCoreItem id={id} shell={shell} />}
      groupPrefix={groupId =>
        groupId === "policy-gateway" && !canSeeGuard
          ? <EnableGuardButton getToken={getToken} workspaceId={activeWorkspace?.id} />
          : null}
    />
  )
}
