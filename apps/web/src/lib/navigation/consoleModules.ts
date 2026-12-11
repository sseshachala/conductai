// Console module IA (story E01-S06). Single source of truth for the shared
// shell's module navigation. Pure data + a pure visibility function so it is
// unit-testable without rendering.
//
// Access here is a UX filter only; the API remains the authority for every
// request (RBAC permissions are enforced server-side).

import type { UserRole } from "@/components/app-shell/types"

export type ModuleStatus = "available" | "preview" | "planned"

export type ModuleId =
  | "overview"
  | "discover"
  | "validate"
  | "guard"
  | "mcp-security"
  | "identity"
  | "sentinel"
  | "assurance"
  | "settings"

export type ModuleIcon = "Spark" | "Eye" | "Check" | "Shield" | "Plug" | "Lock" | "Pulse" | "Doc" | "Gear"

export interface ConsoleModule {
  id: ModuleId
  label: string
  /** Existing route. Required when status is "available". */
  href?: string
  /** Path prefixes that mark this module active. */
  activePrefixes: readonly string[]
  status: ModuleStatus
  icon: ModuleIcon
  /** One-line purpose, used as tooltip / explanatory text. */
  description: string
  /** Roles allowed to see the module. Omit for any signed-in member. */
  roles?: readonly Exclude<UserRole, null>[]
  /** Requires the Guard module to be enabled for the workspace. */
  requiresGuard?: boolean
}

const MEMBER_ROLES = ["admin", "security", "developer", "viewer"] as const

export const CONSOLE_MODULES: readonly ConsoleModule[] = [
  { id: "overview", label: "Overview", href: "/dashboard", activePrefixes: ["/dashboard"], status: "available", icon: "Spark",
    description: "Workspace summary, runs needing attention and Guard status." },
  { id: "discover", label: "Discover", href: "/theguard/discovery", activePrefixes: ["/theguard/discovery", "/theguard/agents"], status: "available", icon: "Eye",
    description: "Agents and tools discovered across the workspace.", requiresGuard: true, roles: ["admin", "security", "developer"] },
  { id: "validate", label: "Validate", activePrefixes: [], status: "planned", icon: "Check",
    description: "Pre-deployment validation of agents and policies. Not yet released." },
  { id: "guard", label: "Guard", href: "/theguard", activePrefixes: ["/theguard", "/logs/guard", "/governance"], status: "available", icon: "Shield",
    description: "Runtime policy, approvals, activity and spend.", requiresGuard: true, roles: MEMBER_ROLES },
  { id: "mcp-security", label: "MCP Security", href: "/integrations", activePrefixes: ["/integrations", "/proxy"], status: "available", icon: "Plug",
    description: "MCP registry and gateway profiles. Dedicated MCP findings are not yet released." },
  { id: "identity", label: "Identity", href: "/agent-identity", activePrefixes: ["/agent-identity"], status: "available", icon: "Lock",
    description: "Agent identities and federation." },
  { id: "sentinel", label: "Sentinel", activePrefixes: [], status: "preview", icon: "Pulse",
    description: "Continuous monitoring and alerting. Preview: not yet available." },
  { id: "assurance", label: "Assurance", href: "/theguard/compliance", activePrefixes: ["/theguard/compliance"], status: "available", icon: "Doc",
    description: "Compliance status and evidence.", requiresGuard: true, roles: ["admin", "security", "developer"] },
  { id: "settings", label: "Settings", href: "/settings", activePrefixes: ["/settings"], status: "available", icon: "Gear",
    description: "Workspace settings, members and credentials." },
]

export interface NavContext {
  role: UserRole
  guardEnabled: boolean
}

export type ModuleVisibility = "visible" | "hidden"

/** Whether a module should appear for this member. Preview/Planned modules are always listed (labelled). */
export function moduleVisibility(m: ConsoleModule, ctx: NavContext): ModuleVisibility {
  if (m.status !== "available") return "visible"
  if (m.requiresGuard && !ctx.guardEnabled) return "hidden"
  if (m.roles && (ctx.role === null || !m.roles.includes(ctx.role))) return "hidden"
  return "visible"
}

export function visibleModules(ctx: NavContext, modules: readonly ConsoleModule[] = CONSOLE_MODULES): ConsoleModule[] {
  return modules.filter(m => moduleVisibility(m, ctx) === "visible")
}

/** Active module: the longest matching prefix wins so /theguard/discovery beats /theguard. */
export function activeModuleId(pathname: string, modules: readonly ConsoleModule[] = CONSOLE_MODULES): ModuleId | null {
  let best: { id: ModuleId; len: number } | null = null
  for (const m of modules) {
    for (const p of m.activePrefixes) {
      if ((pathname === p || pathname.startsWith(p + "/")) && (!best || p.length > best.len)) best = { id: m.id, len: p.length }
    }
  }
  return best?.id ?? null
}

export const STATUS_LABEL: Record<Exclude<ModuleStatus, "available">, string> = {
  preview: "Preview",
  planned: "Planned",
}
