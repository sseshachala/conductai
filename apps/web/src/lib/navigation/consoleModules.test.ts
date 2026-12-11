import { describe, expect, it } from "vitest"
import { CONSOLE_MODULES, activeModuleId, visibleModules, moduleVisibility } from "./consoleModules"
import type { UserRole } from "@/components/app-shell/types"

const labels = (role: UserRole, guardEnabled: boolean) => visibleModules({ role, guardEnabled }).map(m => m.label)

describe("console modules", () => {
  it("lists the nine story modules in order", () => {
    expect(CONSOLE_MODULES.map(m => m.label)).toEqual([
      "Overview", "Discover", "Validate", "Guard", "MCP Security", "Identity", "Sentinel", "Assurance", "Settings",
    ])
  })

  it("never gives a non-available module a link", () => {
    for (const m of CONSOLE_MODULES.filter(m => m.status !== "available")) expect(m.href).toBeUndefined()
    for (const m of CONSOLE_MODULES.filter(m => m.status === "available")) expect(m.href).toBeTruthy()
  })

  it("hides Guard-backed modules when Guard is not enabled", () => {
    expect(labels("admin", false)).toEqual(["Overview", "Validate", "MCP Security", "Identity", "Sentinel", "Settings"])
  })

  it.each([
    ["admin", ["Overview", "Discover", "Validate", "Guard", "MCP Security", "Identity", "Sentinel", "Assurance", "Settings"]],
    ["security", ["Overview", "Discover", "Validate", "Guard", "MCP Security", "Identity", "Sentinel", "Assurance", "Settings"]],
    ["developer", ["Overview", "Discover", "Validate", "Guard", "MCP Security", "Identity", "Sentinel", "Assurance", "Settings"]],
    ["viewer", ["Overview", "Validate", "Guard", "MCP Security", "Identity", "Sentinel", "Settings"]],
  ] as const)("shows the right modules for %s", (role, expected) => {
    expect(labels(role, true)).toEqual(expected)
  })

  it("hides role-gated modules while the role is unknown", () => {
    expect(labels(null, true)).not.toContain("Guard")
    expect(labels(null, true)).not.toContain("Discover")
    expect(labels(null, true)).toContain("Overview")
  })

  it("keeps Preview/Planned modules visible regardless of role", () => {
    const sentinel = CONSOLE_MODULES.find(m => m.id === "sentinel")!
    expect(moduleVisibility(sentinel, { role: null, guardEnabled: false })).toBe("visible")
  })

  it("resolves the most specific active module", () => {
    expect(activeModuleId("/dashboard")).toBe("overview")
    expect(activeModuleId("/theguard")).toBe("guard")
    expect(activeModuleId("/theguard/inbox")).toBe("guard")
    expect(activeModuleId("/theguard/discovery")).toBe("discover")
    expect(activeModuleId("/theguard/compliance")).toBe("assurance")
    expect(activeModuleId("/proxy/gateway-profiles")).toBe("mcp-security")
    expect(activeModuleId("/settings/modules")).toBe("settings")
    expect(activeModuleId("/workflows")).toBeNull()
  })
})
