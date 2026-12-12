// Sidebar grouping config. Pure data + pure functions so grouping, role-based
// hiding and active-group detection are unit-testable without rendering.
//
// Items reference either a console module (consoleModules.ts) or a "core"
// link defined here. Visibility reuses moduleVisibility() for modules; core
// items carry their own Guard / project gates. Access is a UX filter only; the
// API remains the authority.

import {
  CONSOLE_MODULES,
  activeModuleId,
  moduleVisibility,
  type ConsoleModule,
  type ModuleId,
  type NavContext,
} from "./consoleModules"

export type CoreItemId = "lens" | "governance" | "gateways" | "projects" | "workflows" | "registry" | "logs"

export interface CoreItem {
  id: CoreItemId
  label: string
  href: string
  /** Plain startsWith prefixes (matches the pre-grouping sidebar behaviour). */
  activePrefixes: readonly string[]
  /** Prefixes that veto activity (e.g. the hidden report builder under /lens). */
  excludePrefixes?: readonly string[]
  requiresGuard?: boolean
  requiresProjects?: boolean
}

export const CORE_ITEMS: Record<CoreItemId, CoreItem> = {
  lens: { id: "lens", label: "Lens", href: "/lens", activePrefixes: ["/lens"], excludePrefixes: ["/lens/report-builder"] },
  governance: { id: "governance", label: "Governance", href: "/governance", activePrefixes: ["/governance"], requiresGuard: true },
  gateways: { id: "gateways", label: "Gateways", href: "/proxy/gateway-profiles", activePrefixes: ["/proxy"] },
  projects: { id: "projects", label: "Projects", href: "/projects", activePrefixes: ["/projects"], requiresProjects: true },
  workflows: { id: "workflows", label: "Workflows", href: "/workflows", activePrefixes: ["/workflows"] },
  registry: { id: "registry", label: "Registry", href: "/packs", activePrefixes: ["/packs"] },
  logs: { id: "logs", label: "Logs", href: "/logs/guard", activePrefixes: ["/logs", "/runs", "/audit"] },
}

export type NavItemRef = { kind: "module"; id: ModuleId } | { kind: "core"; id: CoreItemId }

const mod = (id: ModuleId): NavItemRef => ({ kind: "module", id })
const core = (id: CoreItemId): NavItemRef => ({ kind: "core", id })

export type NavGroupId = "security" | "policy-gateway" | "build" | "insights"

export interface NavGroup {
  id: NavGroupId
  label: string
  items: readonly NavItemRef[]
  /** Expanded on a first visit (no stored preference). The active group is always expanded. */
  defaultExpanded: boolean
}

/** Ungrouped, above the groups. */
export const TOP_ITEMS: readonly NavItemRef[] = [mod("overview")]
/** Ungrouped, pinned below the scrolling groups. */
export const PINNED_ITEMS: readonly NavItemRef[] = [mod("settings")]

export const NAV_GROUPS: readonly NavGroup[] = [
  // Preview/Planned modules last: non-clickable, badged.
  { id: "security", label: "Security", defaultExpanded: true,
    items: [mod("discover"), mod("guard"), mod("mcp-security"), mod("identity"), mod("sentinel"), mod("validate")] },
  { id: "policy-gateway", label: "Policy & Gateway", defaultExpanded: false, items: [core("governance"), core("gateways")] },
  { id: "build", label: "Build", defaultExpanded: false, items: [core("projects"), core("workflows"), core("registry")] },
  { id: "insights", label: "Insights", defaultExpanded: false, items: [core("lens"), core("logs"), mod("assurance")] },
]

export interface GroupNavContext extends NavContext {
  canSeeProjects: boolean
}

function findModule(id: ModuleId, modules: readonly ConsoleModule[]) {
  return modules.find(m => m.id === id)
}

export function isItemVisible(ref: NavItemRef, ctx: GroupNavContext, modules: readonly ConsoleModule[] = CONSOLE_MODULES): boolean {
  if (ref.kind === "module") {
    const m = findModule(ref.id, modules)
    return !!m && moduleVisibility(m, ctx) === "visible"
  }
  const item = CORE_ITEMS[ref.id]
  if (item.requiresGuard && !ctx.guardEnabled) return false
  if (item.requiresProjects && !ctx.canSeeProjects) return false
  return true
}

export function isItemActive(ref: NavItemRef, pathname: string, modules: readonly ConsoleModule[] = CONSOLE_MODULES): boolean {
  if (ref.kind === "module") return activeModuleId(pathname, modules) === ref.id
  const item = CORE_ITEMS[ref.id]
  if (item.excludePrefixes?.some(p => pathname.startsWith(p))) return false
  return item.activePrefixes.some(p => pathname.startsWith(p))
}

export interface VisibleGroup extends NavGroup {
  /** Visible items only. */
  items: readonly NavItemRef[]
  active: boolean
}

/** Groups with every hidden item removed; groups left empty are dropped entirely. */
export function visibleGroups(
  ctx: GroupNavContext,
  pathname: string,
  groups: readonly NavGroup[] = NAV_GROUPS,
  modules: readonly ConsoleModule[] = CONSOLE_MODULES,
): VisibleGroup[] {
  const out: VisibleGroup[] = []
  for (const g of groups) {
    const items = g.items.filter(r => isItemVisible(r, ctx, modules))
    if (items.length === 0) continue
    out.push({ ...g, items, active: items.some(r => isItemActive(r, pathname, modules)) })
  }
  return out
}

export const NAV_GROUPS_STORAGE_KEY = "conduct:nav-groups"

export type NavGroupPrefs = Partial<Record<NavGroupId, boolean>>

/** Effective expanded state: active group is forced open, else the stored choice, else the group default. */
export function isGroupExpanded(g: Pick<VisibleGroup, "id" | "active" | "defaultExpanded">, prefs: NavGroupPrefs): boolean {
  return g.active || (prefs[g.id] ?? g.defaultExpanded)
}
