"use client"

import { Fragment, type ReactNode } from "react"
import { Icons } from "./icons"
import { ModuleRow } from "./ModuleRow"
import { useNavGroupPrefs } from "@/lib/navigation/useNavGroupPrefs"
import { CONSOLE_MODULES, activeModuleId, type ConsoleModule } from "@/lib/navigation/consoleModules"
import {
  NAV_GROUPS,
  PINNED_ITEMS,
  TOP_ITEMS,
  isGroupExpanded,
  isItemVisible,
  visibleGroups,
  type CoreItemId,
  type GroupNavContext,
  type NavGroup,
  type NavItemRef,
} from "@/lib/navigation/navGroups"
import type { UserRole } from "./types"

export interface GroupedNavProps {
  pathname: string
  collapsed: boolean
  role: UserRole
  guardEnabled: boolean
  canSeeProjects: boolean
  /** Renders a core (non-module) item as an <li>. */
  renderCore: (id: CoreItemId) => ReactNode
  /** Extra content at the top of a group (e.g. the Enable Guard prompt). */
  groupPrefix?: (groupId: NavGroup["id"]) => ReactNode
  groups?: readonly NavGroup[]
  modules?: readonly ConsoleModule[]
}

const listStyle = { listStyle: "none", margin: 0, padding: 0 } as const

function Divider() {
  return <div role="separator" data-nav-divider="" style={{ borderTop: "1px solid var(--border)", margin: "6px 0" }} />
}

/** Grouped, collapsible sidebar navigation. Overview on top, Settings pinned below the scroll area. */
export function GroupedNav(props: GroupedNavProps) {
  const { pathname, collapsed, role, guardEnabled, canSeeProjects, renderCore, groupPrefix, groups = NAV_GROUPS, modules = CONSOLE_MODULES } = props
  const ctx: GroupNavContext = { role, guardEnabled, canSeeProjects }
  const { prefs, setExpanded } = useNavGroupPrefs()
  const activeId = activeModuleId(pathname, modules)
  const byId = new Map(modules.map(m => [m.id, m]))

  const renderItem = (ref: NavItemRef): ReactNode => {
    if (ref.kind === "core") return <Fragment key={`core-${ref.id}`}>{renderCore(ref.id)}</Fragment>
    const m = byId.get(ref.id)
    return m ? <ModuleRow key={`mod-${ref.id}`} module={m} active={activeId === ref.id} collapsed={collapsed} /> : null
  }
  const ungrouped = (refs: readonly NavItemRef[]) => refs.filter(r => isItemVisible(r, ctx, modules))

  const top = ungrouped(TOP_ITEMS)
  const pinned = ungrouped(PINNED_ITEMS)
  const visible = visibleGroups(ctx, pathname, groups, modules)

  return (
    <>
      <nav aria-label="Main" style={{ flex: 1, overflowY: "auto", padding: "4px 10px 8px" }}>
        {top.length > 0 && <ul style={listStyle}>{top.map(renderItem)}</ul>}
        {visible.map(g => {
          const expanded = collapsed || isGroupExpanded(g, prefs)
          const listId = `nav-group-${g.id}`
          return (
            <div key={g.id} data-nav-group={g.id}>
              {collapsed ? (
                <Divider />
              ) : (
                <button
                  type="button"
                  aria-expanded={expanded}
                  aria-controls={listId}
                  onClick={() => setExpanded(g.id, !expanded)}
                  style={{
                    display: "flex", alignItems: "center", gap: 6, width: "100%", textAlign: "left",
                    padding: "12px 10px 5px", background: "transparent", border: "none", cursor: "pointer",
                    fontSize: 10, fontWeight: 700, letterSpacing: ".12em", textTransform: "uppercase",
                    color: g.active ? "var(--accent-text)" : "var(--text-muted)",
                  }}
                >
                  <span aria-hidden style={{ display: "flex", transform: expanded ? undefined : "rotate(-90deg)", transition: "transform 120ms" }}>
                    <Icons.ChevDown />
                  </span>
                  <span style={{ flex: 1 }}>{g.label}</span>
                  {!expanded && <span aria-label={`${g.items.length} items`} style={{ fontWeight: 600, letterSpacing: 0 }}>{g.items.length}</span>}
                </button>
              )}
              {!collapsed && expanded && groupPrefix?.(g.id)}
              <ul id={listId} hidden={!expanded} aria-label={collapsed ? g.label : undefined} style={listStyle}>
                {g.items.map(renderItem)}
              </ul>
            </div>
          )
        })}
      </nav>
      {pinned.length > 0 && (
        <div data-nav-pinned="" style={{ padding: "0 10px 6px", flexShrink: 0 }}>
          <Divider />
          <ul aria-label="Settings" style={listStyle}>{pinned.map(renderItem)}</ul>
        </div>
      )}
    </>
  )
}
