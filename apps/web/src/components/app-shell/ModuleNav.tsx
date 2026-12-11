"use client"

import { Icons } from "./icons"
import { SideNavItem } from "./nav-items"
import {
  CONSOLE_MODULES,
  STATUS_LABEL,
  activeModuleId,
  visibleModules,
  type ConsoleModule,
} from "@/lib/navigation/consoleModules"
import type { UserRole } from "./types"

export interface ModuleNavProps {
  pathname: string
  collapsed: boolean
  role: UserRole
  guardEnabled: boolean
  modules?: readonly ConsoleModule[]
}

/**
 * Shared-shell module navigation. Available modules link to existing routes;
 * Preview/Planned modules render as non-interactive, clearly labelled rows.
 */
export function ModuleNav({ pathname, collapsed, role, guardEnabled, modules = CONSOLE_MODULES }: ModuleNavProps) {
  const items = visibleModules({ role, guardEnabled }, modules)
  const activeId = activeModuleId(pathname, modules)
  return (
    <ul aria-label="Console modules" style={{ listStyle: "none", margin: 0, padding: 0 }}>
      {items.map(m => {
        const Icon = Icons[m.icon]
        if (m.status !== "available" || !m.href) {
          const label = STATUS_LABEL[m.status === "available" ? "planned" : m.status]
          return (
            <li key={m.id} data-module-status={m.status}>
              <div
                aria-disabled="true"
                title={m.description}
                style={{
                  display: "flex", alignItems: "center", justifyContent: collapsed ? "center" : "flex-start",
                  gap: 8, padding: "8px 10px", borderRadius: 9, fontSize: 13.5,
                  color: "var(--text-muted)", marginBottom: 1, cursor: "default",
                }}
              >
                <span aria-hidden style={{ flexShrink: 0, display: "flex" }}><Icon /></span>
                {collapsed ? (
                  <span style={{ position: "absolute", width: 1, height: 1, overflow: "hidden", clip: "rect(0 0 0 0)" }}>{m.label} ({label})</span>
                ) : (
                  <>
                    <span style={{ flex: 1 }}>{m.label}</span>
                    <span style={{
                      fontSize: 10, fontWeight: 700, padding: "1px 7px", borderRadius: 20,
                      border: "1px dashed var(--border)", color: "var(--text-3)", textTransform: "uppercase", letterSpacing: ".06em",
                    }}>
                      {label}
                    </span>
                  </>
                )}
              </div>
            </li>
          )
        }
        return (
          <li key={m.id} data-module-status="available">
            <SideNavItem href={m.href} label={m.label} icon={<Icon />} active={activeId === m.id} collapsed={collapsed} />
          </li>
        )
      })}
    </ul>
  )
}
