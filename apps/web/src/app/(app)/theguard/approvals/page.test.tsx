import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { ReactNode } from "react"

const state = vi.hoisted(() => ({ fetch: vi.fn(), canDecide: true }))
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }))
vi.mock("@/hooks/useAuthFetch", () => ({ useAuthFetch: () => ({ workspaceId: "ws-1", authFetch: state.fetch }) }))
vi.mock("@/hooks/useGuardRole", () => ({
  useGuardRole: () => ({ role: null, loading: false, permissions: { canDecideApprovals: state.canDecide } }),
}))
vi.mock("@/components/AppShell", () => ({ default: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/components/guard/GuardShell", () => ({ GuardShell: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/components/guard/common", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/guard/common")>()),
  GuardPageHeader: ({ title }: { title: string }) => <h1>{title}</h1>,
}))
vi.mock("@/lib/api/client", () => ({ API: "https://api.example" }))
import ApprovalsPage from "./page"

const future = new Date(Date.now() + 20 * 60_000).toISOString()
const base = {
  rule_pack: null, rule_message: "prod deploys need approval", tool_name: "deploy", tool_input: {},
  requester_email: null, requester_agent_ident: null, session_id: null, source_run_id: null,
  source_block_id: null, approval_group: null, approval_type: "any_authorized", decided_by_email: "sec@x.io",
  decided_reason: null, decided_at: null, latency_ms: 1000, created_at: new Date().toISOString(),
  timeout_at: future, url: "https://app/approvals/x",
}
const rows = [
  { ...base, id: "a-approved", rule_id: "r-approved", status: "approved", state: "approved",
    requester_actor: "user:user_dev", surface: "cursor" },
  { ...base, id: "a-used", rule_id: "r-used", status: "approved", state: "used", consumed_at: new Date().toISOString(),
    requester_email: "dev@x.io", surface: "workflow-agent" },
  { ...base, id: "a-revoked", rule_id: "r-revoked", status: "revoked", state: "revoked",
    revoked_by_email: "sec@x.io", revoked_at: new Date().toISOString(), revoked_reason: "wrong window", surface: "lens" },
  { ...base, id: "a-expired", rule_id: "r-expired", status: "timed_out", surface: "codex", decided_by_email: null },
]

function respond(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

beforeEach(() => {
  vi.clearAllMocks()
  state.canDecide = true
  state.fetch.mockImplementation(async () => respond({ workspace_id: "ws-1", items: rows,
    counts: { pending: 0, approved: 1, used: 1, revoked: 1, rejected: 0, timed_out: 1 } }))
})
afterEach(cleanup)

function card(ruleId: string) {
  return screen.getByText(ruleId).closest("[id^='approval-']") as HTMLElement
}

it("labels approved, used, revoked and expired requests with requester and surface", async () => {
  render(<ApprovalsPage />)
  await screen.findByText("r-approved")
  expect(within(card("r-approved")).getByText("Approved")).toBeInTheDocument()
  expect(within(card("r-approved")).getByText(/user:user_dev/)).toBeInTheDocument()
  expect(within(card("r-approved")).getByText(/usable once, expires in/)).toBeInTheDocument()
  expect(within(card("r-used")).getByText("Used")).toBeInTheDocument()
  expect(within(card("r-used")).getByText("workflow-agent", { exact: false })).toBeInTheDocument()
  expect(within(card("r-revoked")).getByText("Revoked")).toBeInTheDocument()
  expect(within(card("r-revoked")).getByText(/Revoked: .wrong window./)).toBeInTheDocument()
  expect(within(card("r-expired")).getByText("Expired")).toBeInTheDocument()
})

it("offers Revoke only on approved-unused requests and posts the reason", async () => {
  render(<ApprovalsPage />)
  await screen.findByText("r-approved")
  expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(1)
  const button = within(card("r-approved")).getByRole("button", { name: "Revoke" })
  expect(button).toBeDisabled()
  fireEvent.change(screen.getByLabelText("Revoke reason for a-approved"), { target: { value: "wrong window" } })
  fireEvent.click(button)
  await waitFor(() => expect(state.fetch).toHaveBeenCalledWith(
    "https://api.example/guard/approvals/a-approved/revoke",
    expect.objectContaining({ method: "POST", body: JSON.stringify({ reason: "wrong window" }) })))
})

it("hides Revoke without platform.approvals.decide", async () => {
  state.canDecide = false
  render(<ApprovalsPage />)
  await screen.findByText("r-approved")
  expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull()
})

it("explains a 409 when the approval was used before the revoke landed", async () => {
  render(<ApprovalsPage />)
  await screen.findByText("r-approved")
  state.fetch.mockImplementationOnce(async () => respond({ detail: "This approval cannot be revoked (already used)." }, 409))
  fireEvent.change(screen.getByLabelText("Revoke reason for a-approved"), { target: { value: "x" } })
  fireEvent.click(within(card("r-approved")).getByRole("button", { name: "Revoke" }))
  expect(await screen.findByText("This approval cannot be revoked (already used).")).toBeInTheDocument()
})

it("shows an access message on 403 and an empty state when there is nothing", async () => {
  state.fetch.mockImplementation(async () => respond({ detail: "forbidden" }, 403))
  const { unmount } = render(<ApprovalsPage />)
  expect(await screen.findByRole("alert")).toHaveTextContent("platform.approvals.decide")
  unmount()
  state.fetch.mockImplementation(async () => respond({ workspace_id: "ws-1", items: [] }))
  render(<ApprovalsPage />)
  expect(await screen.findByText("No pending approvals.")).toBeInTheDocument()
})
