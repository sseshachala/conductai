import { describe, expect, it } from "vitest"
import { attentionEmptyCopy, overviewState } from "./dashboardState"

describe("overviewState", () => {
  it("loading before first response", () => {
    expect(overviewState({ loading: true, error: null, hasData: false, agentCount: 0 })).toBe("loading")
  })
  it("unavailable when failed with no prior data", () => {
    expect(overviewState({ loading: false, error: "500", hasData: false, agentCount: 0 })).toBe("unavailable")
  })
  it("stale when refresh fails but data exists", () => {
    expect(overviewState({ loading: false, error: "Network error", hasData: true, agentCount: 3 })).toBe("stale")
  })
  it("empty when loaded with no agents", () => {
    expect(overviewState({ loading: false, error: null, hasData: true, agentCount: 0 })).toBe("empty")
  })
  it("ready otherwise", () => {
    expect(overviewState({ loading: false, error: null, hasData: true, agentCount: 2 })).toBe("ready")
  })
})

describe("attentionEmptyCopy", () => {
  it("never claims all clear or protection", () => {
    for (const st of ["ready", "stale", "empty"] as const) {
      for (const g of [true, false]) {
        expect(attentionEmptyCopy(st, g)).not.toMatch(/all clear|protected|secure/i)
      }
    }
  })
  it("flags stale and partial data", () => {
    expect(attentionEmptyCopy("stale", false)).toMatch(/out of date/)
    expect(attentionEmptyCopy("ready", true)).toMatch(/could not be loaded/)
  })
})
