import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
vi.mock("@/components/glens/AskLensLink", () => ({ AskLensLink: () => null }))
vi.mock("@/hooks/useAuthFetch", () => ({ useAuthFetch: () => ({ authFetch: vi.fn(), workspaceId: "w" }) }))
import { ActivityHeader, ActivityRow, type AuditEvent } from "../ActivityRow"
import { BlockReceiptCard } from "../BlockReceiptCard"
import { clientLabel, formatOriginLine } from "./origin"

afterEach(cleanup)

const origin = {
  hook_session_id: "abc123def456", hostname: "Sudhi-MBP", os_info: "macOS 15",
  ai_tool: "claude-code", client_version: "2.1.3", client_ip: "73.1.2.3",
}

describe("origin formatting", () => {
  it("builds the receipt origin line", () => {
    expect(formatOriginLine(origin)).toBe("session abc123… on Sudhi-MBP (macOS 15) · Claude Code 2.1.3 · 73.1.2.3")
  })
  it("returns null when nothing is known and hides unknown clients", () => {
    expect(formatOriginLine({})).toBeNull()
    expect(clientLabel("unknown", "1.0")).toBeNull()
  })
})

const ev: AuditEvent = {
  id: "e1", ts: "2026-10-03T12:00:00Z", user_email: "a@example.test",
  tool_call: "Bash", input_summary: "ls", decision: "allowed", rule_id: null, ...origin,
}

describe("ActivityRow origin columns", () => {
  const cols = ["time", "session", "host", "os", "client"] as const
  it("renders session, host, os and client with filter links", () => {
    render(<ActivityRow ev={ev} visibleColumns={cols} />)
    expect(screen.getByRole("link", { name: "abc123…" })).toHaveAttribute("href", "/logs/guard?hook_session_id=abc123def456")
    expect(screen.getByRole("link", { name: "Sudhi-MBP" })).toHaveAttribute("href", "/logs/guard?hostname=Sudhi-MBP")
    expect(screen.getByText("macOS 15")).toBeInTheDocument()
    expect(screen.getByText("Claude Code 2.1.3")).toBeInTheDocument()
  })
  it("shows dashes for rows without origin", () => {
    render(<ActivityRow ev={{ ...ev, hook_session_id: null, hostname: null, os_info: null, ai_tool: "unknown" }} visibleColumns={cols} />)
    expect(screen.getAllByText("—").length).toBe(4)
  })
  it("header lists the origin columns", () => {
    render(<ActivityHeader visibleColumns={cols} />)
    for (const label of ["Session", "Host", "OS", "Client"]) expect(screen.getByText(label)).toBeInTheDocument()
  })
})

describe("BlockReceiptCard origin", () => {
  const receipt = {
    receipt_id: "r1", ts: "2026-09-07T21:00:00Z", decision: "blocked", rule_id: "x", rule_message: "m",
    provider: null, model: null, input_summary: null, evaluated_rules: null, defense_score: null,
    conductai_run_id: null, ...origin,
  }
  it("shows the origin line", () => {
    render(<BlockReceiptCard receipt={receipt} />)
    expect(screen.getByTestId("receipt-origin").textContent).toBe(
      "Blocked · session abc123… on Sudhi-MBP (macOS 15) · Claude Code 2.1.3 · 73.1.2.3")
  })
  it("omits it for rows without origin", () => {
    render(<BlockReceiptCard receipt={{ ...receipt, hook_session_id: null, hostname: null, os_info: null, client_ip: null, client_version: null, ai_tool: "unknown" }} />)
    expect(screen.queryByTestId("receipt-origin")).toBeNull()
  })
})
