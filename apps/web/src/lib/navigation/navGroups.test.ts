import { describe, expect, it } from "vitest"
import { CONSOLE_MODULES } from "./consoleModules"
import { CORE_ITEMS, NAV_GROUPS, PINNED_ITEMS, TOP_ITEMS, isGroupExpanded, visibleGroups, type GroupNavContext, type NavItemRef } from "./navGroups"

const ctx = (over: Partial<GroupNavContext> = {}): GroupNavContext => ({ role: "admin", guardEnabled: true, canSeeProjects: true, ...over })
const key = (r: NavItemRef) => `${r.kind}:${r.id}`
const ids = (c: GroupNavContext, path = "/dashboard") => visibleGroups(c, path).map(g => [g.id, g.items.map(key)])

describe("nav group config", () => {
  it("defines the four groups in order, with Preview/Planned last in Security", () => {
    expect(NAV_GROUPS.map(g => g.label)).toEqual(["Security", "Policy & Gateway", "Build", "Insights"])
    expect(NAV_GROUPS[0].items.map(key)).toEqual([
      "module:discover", "module:guard", "module:mcp-security", "module:identity", "module:sentinel", "module:validate",
    ])
  })

  it("places every module and core item exactly once, with Overview/Settings ungrouped", () => {
    const all = [...TOP_ITEMS, ...NAV_GROUPS.flatMap(g => g.items), ...PINNED_ITEMS].map(key)
    expect(new Set(all).size).toBe(all.length)
    expect(all.filter(k => k.startsWith("module:")).sort()).toEqual(CONSOLE_MODULES.map(m => `module:${m.id}`).sort())
    expect(all.filter(k => k.startsWith("core:")).sort()).toEqual(Object.keys(CORE_ITEMS).map(k => `core:${k}`).sort())
  })

  it("keeps every existing URL", () => {
    expect(Object.fromEntries(Object.values(CORE_ITEMS).map(i => [i.id, i.href]))).toEqual({
      lens: "/lens", governance: "/governance", gateways: "/proxy/gateway-profiles", projects: "/projects",
      workflows: "/workflows", registry: "/packs", logs: "/logs/guard",
    })
  })
})

describe("visibleGroups", () => {
  it("shows everything for an admin with Guard on", () => {
    expect(ids(ctx())).toEqual([
      ["security", ["module:discover", "module:guard", "module:mcp-security", "module:identity", "module:sentinel", "module:validate"]],
      ["policy-gateway", ["core:governance", "core:gateways"]],
      ["build", ["core:projects", "core:workflows", "core:registry"]],
      ["insights", ["core:lens", "core:logs", "module:assurance"]],
    ])
  })

  it("hides Guard-backed items when Guard is off, but keeps the groups that still have items", () => {
    const g = ids(ctx({ guardEnabled: false }))
    expect(g.map(x => x[0])).toEqual(["security", "policy-gateway", "build", "insights"])
    expect(g[0][1]).toEqual(["module:mcp-security", "module:identity", "module:sentinel", "module:validate"])
    expect(g[1][1]).toEqual(["core:gateways"])
    expect(g[3][1]).toEqual(["core:lens", "core:logs"])
  })

  it("hides role-restricted items for a viewer and never leaks them", () => {
    const flat = ids(ctx({ role: "viewer" })).flatMap(g => g[1] as string[])
    expect(flat).not.toContain("module:discover")
    expect(flat).not.toContain("module:assurance")
    expect(flat).toContain("module:guard")
  })

  it("hides the Build items that need projects access, and drops a group whose items are all hidden", () => {
    const groups = [{ id: "build" as const, label: "Build", defaultExpanded: false, items: [{ kind: "core", id: "projects" } as const] }]
    expect(visibleGroups(ctx({ canSeeProjects: false }), "/", groups)).toEqual([])
  })

  it("flags the group containing the active route", () => {
    const active = (p: string) => visibleGroups(ctx(), p).filter(g => g.active).map(g => g.id)
    expect(active("/dashboard")).toEqual([])
    expect(active("/theguard/discovery")).toEqual(["security"])
    expect(active("/workflows/abc")).toEqual(["build"])
    expect(active("/projects/1")).toEqual(["build"])
    expect(active("/proxy/gateway-profiles")).toEqual(["security", "policy-gateway"]) // /proxy also marks MCP Security, as before
    expect(active("/runs/1")).toEqual(["insights"])
    expect(active("/theguard/compliance")).toEqual(["insights"])
  })

  it("does not mark Lens active on the report builder", () => {
    expect(visibleGroups(ctx(), "/lens/report-builder").some(g => g.active)).toBe(false)
  })
})

describe("isGroupExpanded", () => {
  const g = (active: boolean, defaultExpanded: boolean) => ({ id: "build" as const, active, defaultExpanded })
  it("uses the default, then the stored preference", () => {
    expect(isGroupExpanded(g(false, false), {})).toBe(false)
    expect(isGroupExpanded(g(false, true), {})).toBe(true)
    expect(isGroupExpanded(g(false, true), { build: false })).toBe(false)
    expect(isGroupExpanded(g(false, false), { build: true })).toBe(true)
  })
  it("forces the active group open regardless of preference", () => {
    expect(isGroupExpanded(g(true, false), { build: false })).toBe(true)
  })
})
