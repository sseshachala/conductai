import { describe, expect, it } from "vitest"
import { CONSOLE_MODULES } from "./consoleModules"
import { CORE_ITEMS } from "./navGroups"
import { routeExists } from "./routeExists"
import { PROTECTION_COPY, protectionStatus, recommendedActions, type ProtectionStatus } from "./overviewProtection"

const base = { viewState: "ready" as const, guardLoading: false, guardUnavailable: false, guardSynced: true as boolean | null }

describe("protectionStatus", () => {
  it("reporting only when everything loaded and a machine has synced", () => {
    expect(protectionStatus(base)).toBe("reporting")
  })
  it("failed fetch is unknown, never reporting", () => {
    expect(protectionStatus({ ...base, viewState: "unavailable" })).toBe("unknown")
  })
  it("Guard unavailable is unknown even with good dashboard data", () => {
    expect(protectionStatus({ ...base, guardUnavailable: true })).toBe("unknown")
  })
  it("unknown sync state is unknown", () => {
    expect(protectionStatus({ ...base, guardSynced: null })).toBe("unknown")
  })
  it("stale refresh is stale", () => {
    expect(protectionStatus({ ...base, viewState: "stale" })).toBe("stale")
  })
  it("zero agents or no synced machines is not_enrolled", () => {
    expect(protectionStatus({ ...base, viewState: "empty" })).toBe("not_enrolled")
    expect(protectionStatus({ ...base, guardSynced: false })).toBe("not_enrolled")
  })
  it("still loading is loading", () => {
    expect(protectionStatus({ ...base, viewState: "loading" })).toBe("loading")
    expect(protectionStatus({ ...base, guardLoading: true })).toBe("loading")
  })
  it("no status copy claims protection or safety", () => {
    for (const c of Object.values(PROTECTION_COPY)) {
      expect(`${c.title} ${c.detail}`).not.toMatch(/fully protected|you are protected|all clear|secure\b|safe\b/i)
    }
  })
})

describe("recommendedActions", () => {
  const all = (status: ProtectionStatus) =>
    recommendedActions({ status, needsAttention: 3, policyBlocksToday: 2, developersNearLimit: 1, agentCount: 0 })

  it("emits no count-based actions while loading or unknown", () => {
    for (const s of ["loading", "unknown"] as const) {
      expect(all(s).filter(a => ["attention", "blocks", "spend"].includes(a.id))).toEqual([])
    }
  })
  it("links counts to attention, activity and spend pages", () => {
    const hrefs = Object.fromEntries(all("reporting").map(a => [a.id, a.href]))
    expect(hrefs).toMatchObject({ attention: "/runs?filter=waiting", blocks: "/theguard/activity", spend: "/theguard/spend", evidence: "/theguard/compliance" })
  })
  it("offers enrolment when nothing is enrolled", () => {
    expect(all("not_enrolled").map(a => a.id)).toEqual(expect.arrayContaining(["connect", "playbook"]))
  })
  it("every recommended href is a real route", () => {
    for (const s of ["loading", "unknown", "stale", "not_enrolled", "reporting"] as const) {
      for (const a of all(s)) expect(routeExists(a.href), `${a.id} -> ${a.href}`).toBe(true)
    }
  })
})

describe("navigation links", () => {
  it("every available module href is a real route", () => {
    for (const m of CONSOLE_MODULES.filter(m => m.status === "available")) expect(routeExists(m.href!), m.label).toBe(true)
  })
  it("every core item href is a real route", () => {
    for (const i of Object.values(CORE_ITEMS)) expect(routeExists(i.href), i.label).toBe(true)
  })
  it("routeExists rejects unknown routes", () => {
    expect(routeExists("/definitely-not-a-route")).toBe(false)
  })
})
