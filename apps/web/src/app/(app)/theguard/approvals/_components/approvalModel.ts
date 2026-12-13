// Types and lifecycle helpers for the Guard approvals page (#1140, #2687).
//
// `state` comes from the API (pending | approved | used | rejected | revoked |
// expired). Older APIs only send `status`; approvalState() derives the same
// label so the page renders either way.

export type ApprovalStatus = "pending" | "approved" | "rejected" | "timed_out" | "revoked"
export type ApprovalState = "pending" | "approved" | "used" | "rejected" | "revoked" | "expired"
export type ApprovalFilter = "pending" | "approved" | "used" | "rejected" | "revoked" | "timed_out" | "all"

export interface ApprovalRow {
  id: string
  rule_id: string
  rule_pack: string | null
  rule_message: string | null
  tool_name: string | null
  tool_input: Record<string, unknown>
  requester_email: string | null
  requester_agent_ident: string | null
  requester_actor?: string | null
  surface: string
  session_id: string | null
  source_run_id: string | null
  source_block_id: string | null
  approval_group: string | null
  approval_type: string
  status: ApprovalStatus
  state?: ApprovalState
  decided_by_email: string | null
  decided_reason: string | null
  decided_at: string | null
  latency_ms: number | null
  created_at: string
  timeout_at: string
  url: string
  consumed_at?: string | null
  revoked_at?: string | null
  revoked_by_email?: string | null
  revoked_reason?: string | null
}

export interface ApprovalCounts {
  pending: number
  approved: number
  used: number
  rejected: number
  revoked: number
  timed_out: number
}

export interface ListOut {
  workspace_id: string
  items: ApprovalRow[]
  counts?: Partial<ApprovalCounts>
}

export const EMPTY_COUNTS: ApprovalCounts = {
  pending: 0, approved: 0, used: 0, rejected: 0, revoked: 0, timed_out: 0,
}

export const STATE_LABEL: Record<ApprovalState, string> = {
  pending:  "Pending",
  approved: "Approved",
  used:     "Used",
  rejected: "Rejected",
  revoked:  "Revoked",
  expired:  "Expired",
}

export const FILTER_LABEL: Record<Exclude<ApprovalFilter, "all">, string> = {
  pending:   "Pending",
  approved:  "Approved",
  used:      "Used",
  rejected:  "Rejected",
  revoked:   "Revoked",
  timed_out: "Expired",
}

export const DECIDE_PERMISSION = "platform.approvals.decide"

export function approvalState(row: Pick<ApprovalRow, "status" | "state" | "consumed_at">): ApprovalState {
  if (row.state) return row.state
  if (row.status === "approved" && row.consumed_at) return "used"
  if (row.status === "timed_out") return "expired"
  return row.status as ApprovalState
}

/** Only an approved request that was not used yet can be revoked from this page. */
export function canRevoke(row: ApprovalRow): boolean {
  return approvalState(row) === "approved"
}

export function requesterLabel(row: ApprovalRow): string {
  return row.requester_email || row.requester_actor || "unknown"
}

export function timeUntil(iso: string, now: number = Date.now()): string {
  const diff = new Date(iso).getTime() - now
  if (diff <= 0) return "expired"
  const sec = Math.floor(diff / 1000)
  if (sec < 60) return `${sec}s`
  const min = Math.floor(sec / 60)
  if (min < 60) return `${min}m`
  return `${Math.floor(min / 60)}h`
}

/** Readable message for a failed approvals call. */
export async function errorMessage(res: Response, action: string): Promise<string> {
  if (res.status === 403) {
    return `You need approver rights (${DECIDE_PERMISSION}; admin or security role) for ${action}.`
  }
  const body = await res.json().catch(() => null) as { detail?: unknown } | null
  const detail = typeof body?.detail === "string" ? body.detail : null
  if (res.status === 404) return detail || "This approval request was not found."
  return detail || `HTTP ${res.status}`
}
