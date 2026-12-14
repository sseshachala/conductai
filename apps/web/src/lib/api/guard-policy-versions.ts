// Reviewed Guard policy versions (#2687 slice 3).
// Effective (published) vs saved (draft) state, diff, publish, rollback.
import type { AuthFetch } from "./client"
import { base } from "./guard-http"

export type PolicyMode = "direct" | "reviewed"
export type ClientSyncStatus = "current" | "stale"

export interface PolicyDiffEntry {
  rule_id: string
  personas: string[]
  action?: string | null
  fields?: string[]
  before?: Record<string, unknown>
  after?: Record<string, unknown>
}

export interface PolicyDiff {
  initial: boolean
  added: PolicyDiffEntry[]
  removed: PolicyDiffEntry[]
  changed: PolicyDiffEntry[]
  packs: { slug: string; from: string | null; to: string | null }[]
  counts: { added: number; removed: number; changed: number }
}

export interface PolicyVersion {
  version: number
  source: "publish" | "rollback"
  based_on_version: number | null
  rolled_back_from: number | null
  published_by: string
  published_by_email: string | null
  published_at: string
  note: string | null
  content_hash: string
  diff_summary: Partial<PolicyDiff>
}

export interface PolicyClientSync {
  client_key: string
  client_kind: string
  label: string | null
  /** Email of the person the client's agent identity belongs to, when known. */
  owner_email?: string | null
  policy_version: number | null
  policy_hash: string
  synced_at: string
  status: ClientSyncStatus
}

export interface PolicyPublishState {
  mode: PolicyMode
  published: PolicyVersion | null
  effective_policy_hash: string
  draft_hash: string
  base_version: number
  draft_has_changes: boolean
  clients: PolicyClientSync[]
  stale_clients: number
}

export interface PolicyDraftDiff {
  mode: PolicyMode
  base_version: number
  draft_hash: string
  has_changes: boolean
  diff: PolicyDiff
}

export interface PolicyDiscardResult {
  discarded: { added: number; removed: number; changed: number }
  matches_published: boolean
  remaining_changes: number
}

export interface PolicyPublishResult {
  version: PolicyVersion
  effective_policy_hash: string
}

/** HTTP error that keeps the status and the 409 conflict code. */
export class PolicyVersionError extends Error {
  status: number
  code: string | null

  constructor(status: number, message: string, code: string | null = null) {
    super(message)
    this.name = "PolicyVersionError"
    this.status = status
    this.code = code
  }
}

async function call<T>(f: AuthFetch, url: string, init?: RequestInit): Promise<T> {
  const res = await f(url, init)
  if (res.ok) return res.json() as Promise<T>
  let message = `Request failed (${res.status})`
  let code: string | null = null
  try {
    const body = await res.json()
    const detail = body?.detail
    if (typeof detail === "string") message = detail
    else if (detail && typeof detail === "object") {
      message = detail.message ?? message
      code = detail.code ?? null
    }
  } catch {
    // non-JSON error body: keep the status message
  }
  if (res.status === 403 && message.startsWith("Request failed")) {
    message = "You do not have permission for this action."
  }
  throw new PolicyVersionError(res.status, message, code)
}

const q = (workspaceId: string) => `workspace_id=${encodeURIComponent(workspaceId)}`

function postJson(body: unknown): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
}

export const policyVersions = {
  state: (f: AuthFetch, workspaceId: string) =>
    call<PolicyPublishState>(f, `${base()}/policies/publish-state?${q(workspaceId)}`),
  draftDiff: (f: AuthFetch, workspaceId: string) =>
    call<PolicyDraftDiff>(f, `${base()}/policies/draft-diff?${q(workspaceId)}`),
  list: (f: AuthFetch, workspaceId: string, limit = 20) =>
    call<PolicyVersion[]>(f, `${base()}/policies/versions?${q(workspaceId)}&limit=${limit}`),
  publish: (f: AuthFetch, workspaceId: string, body: { base_version: number; draft_hash: string; note?: string }) =>
    call<PolicyPublishResult>(f, `${base()}/policies/publish?${q(workspaceId)}`, postJson(body)),
  discardDraft: (f: AuthFetch, workspaceId: string, body: { base_version: number; draft_hash: string }) =>
    call<PolicyDiscardResult>(f, `${base()}/policies/draft/discard?${q(workspaceId)}`, postJson(body)),
  rollback: (f: AuthFetch, workspaceId: string, version: number, body: { base_version: number; note?: string }) =>
    call<PolicyPublishResult>(f, `${base()}/policies/versions/${version}/rollback?${q(workspaceId)}`, postJson(body)),
}
