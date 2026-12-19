import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"
import { ProtectionBanner } from "./ProtectionBanner"
import { GuardSnapshotPanel } from "./GuardSnapshotPanel"
import { recommendedActions, type ProtectionStatus } from "@/lib/navigation/overviewProtection"

describe("ProtectionBanner", () => {
  it.each(["loading", "unknown", "stale", "not_enrolled", "reporting"] as ProtectionStatus[])("%s never says protected", status => {
    render(<ProtectionBanner status={status} actions={[]} />)
    expect(screen.getByTestId("protection-status")).not.toHaveTextContent(/fully protected|you are protected|all clear/i)
  })
  it("renders recommended actions as links to real pages", () => {
    const actions = recommendedActions({ status: "reporting", needsAttention: 2, policyBlocksToday: 0, developersNearLimit: 0, agentCount: 4 })
    render(<ProtectionBanner status="reporting" actions={actions} />)
    expect(screen.getByRole("link", { name: /2 runs needing attention/ })).toHaveAttribute("href", "/runs?filter=waiting")
  })
})

describe("GuardSnapshotPanel unknown state", () => {
  it("shows unknown, not healthy, when Guard is unavailable", () => {
    render(<GuardSnapshotPanel tokenUsage={null} spendCapUsd={null} guardSnapshot={undefined} guardUnavailable />)
    expect(screen.getByTestId("guard-snapshot-unknown")).toBeInTheDocument()
    expect(screen.queryByText(/All developers within limits/)).toBeNull()
    expect(screen.queryByText("On track")).toBeNull()
    expect(screen.queryByText("No policy blocks today")).toBeNull()
  })
  it("shows reporting when a snapshot loaded", () => {
    render(<GuardSnapshotPanel tokenUsage={null} spendCapUsd={null} guardSnapshot={{}} />)
    expect(screen.getByText("reporting")).toBeInTheDocument()
  })
})
