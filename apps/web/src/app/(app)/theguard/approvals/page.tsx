"use client"

import { useCallback, useEffect, useState } from "react"
import { useSearchParams } from "next/navigation"
import AppShell from "@/components/AppShell"
import { GuardShell } from "@/components/guard/GuardShell"
import {
  GuardBadge,
  GuardFilterBar,
  GuardList,
  GuardPageHeader,
  timeAgo,
  type FilterPill,
} from "@/components/guard/common"
import { useAuthFetch } from "@/hooks/useAuthFetch"
import { usePolledFetch, useLatestRequest } from "@/hooks/usePolledFetch"
import { API } from "@/lib/api/client"
import { AgentAvatar } from "@/components/guard/AgentAvatar"
import { useGuardRole } from "@/hooks/useGuardRole"
import {
  EMPTY_COUNTS,
  FILTER_LABEL,
  STATE_LABEL,
  approvalState,
  canRevoke,
  errorMessage,
  requesterLabel,
  timeUntil,
  type ApprovalCounts,
  type ApprovalFilter,
  type ApprovalRow,
  type ListOut,
} from "./_components/approvalModel"
import { RevokeControl } from "./_components/RevokeControl"


// ─── Page ──────────────────────────────────────────────────────────────────

export default function ApprovalsPage() {
  const { authFetch, workspaceId } = useAuthFetch()
  const searchParams = useSearchParams()
  const highlight = searchParams?.get("highlight") ?? null
  const { permissions } = useGuardRole()
  const canDecide = permissions.canDecideApprovals
  const [filter, setFilter] = useState<ApprovalFilter>(highlight ? "all" : "pending")
  const [items, setItems] = useState<ApprovalRow[]>([])
  // Workspace-wide status counts — filled from data.counts each load so
  // the pills show real numbers regardless of the active filter (#1887).
  const [statusCounts, setStatusCounts] = useState<ApprovalCounts>(EMPTY_COUNTS)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [forbidden, setForbidden] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [reasonMap, setReasonMap] = useState<Record<string, string>>({})
  const [lastFetched, setLastFetched] = useState<Date | null>(null)

  const beginLoad = useLatestRequest()

  const load = useCallback(async (opts?: { background?: boolean }) => {
    if (!workspaceId) return
    const background = !!opts?.background
    const isCurrent = beginLoad()
    if (!background) {
      setLoading(true)
      setErr(null)
    }
    try {
      const url = `${API}/guard/approvals?status=${filter}&limit=100`
      const res = await authFetch(url)
      if (!res.ok) {
        if (isCurrent()) setForbidden(res.status === 403)
        throw new Error(await errorMessage(res, "viewing approvals"))
      }
      const data: ListOut = await res.json()
      if (!isCurrent()) return
      setForbidden(false)
      setItems(data.items)
      if (data.counts) setStatusCounts({ ...EMPTY_COUNTS, ...data.counts })
      setLastFetched(new Date())
    } catch (e) {
      if (isCurrent() && !background) setErr((e as Error).message)
    } finally {
      if (!background && isCurrent()) setLoading(false)
    }
  }, [authFetch, workspaceId, filter, beginLoad])

  useEffect(() => {
    load()
  }, [load])

  // Poll every 15s while viewing pending (pauses while the tab is hidden).
  usePolledFetch(() => { void load({ background: true }) }, 15_000, filter === "pending")

  useEffect(() => {
    if (!highlight || items.length === 0) return
    if (items.some(r => r.id === highlight)) {
      setExpandedId(highlight)
      const el = typeof document !== "undefined" ? document.getElementById(`approval-${highlight}`) : null
      el?.scrollIntoView({ behavior: "smooth", block: "center" })
    }
  }, [highlight, items])

  const decide = useCallback(
    async (row: ApprovalRow, decision: "approved" | "rejected") => {
      setBusyId(row.id)
      try {
        const reason = (reasonMap[row.id] || "").trim() || undefined
        const res = await authFetch(`${API}/guard/approvals/${row.id}/decide`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ decision, reason }),
        })
        if (!res.ok) throw new Error(await errorMessage(res, "deciding approvals"))
        await load()
      } catch (e) {
        setErr((e as Error).message)
      } finally {
        setBusyId(null)
      }
    },
    [authFetch, load, reasonMap],
  )

  const revoke = useCallback(
    async (row: ApprovalRow, reason: string) => {
      setBusyId(row.id)
      setErr(null)
      try {
        const res = await authFetch(`${API}/guard/approvals/${row.id}/revoke`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason }),
        })
        if (!res.ok) throw new Error(await errorMessage(res, "revoking approvals"))
        await load()
      } catch (e) {
        setErr((e as Error).message)
      } finally {
        setBusyId(null)
      }
    },
    [authFetch, load],
  )

  // Pill counts read from the workspace-wide statusCounts returned by
  // the API (populated in `load` above). Kept as a local `counts` alias
  // so the FilterBar wiring below doesn't change shape.
  const counts = statusCounts

  return (
    <AppShell>
      <GuardShell lastFetched={lastFetched}>
        <GuardPageHeader
          title="Approvals"
          description="Human-in-the-loop pauses triggered by Guard rules with action=approval."
          lastUpdated={lastFetched}
        />
        <GuardFilterBar<ApprovalFilter>
          pills={([
            ...(Object.keys(FILTER_LABEL) as (keyof typeof FILTER_LABEL)[]).map(value => ({
              value, label: FILTER_LABEL[value], count: counts[value],
            })),
            { value: "all", label: "All" },
          ]) as readonly FilterPill<ApprovalFilter>[]}
          active={filter}
          onChange={setFilter}
        />

        {forbidden && (
          <div role="alert" style={{ padding: 12, borderRadius: 6, background: "var(--warn-bg)", color: "var(--warn)", fontSize: 13, marginBottom: 16 }}>
            Viewing and deciding approvals needs approver rights (platform.approvals.decide), which the admin and
            security roles have. Ask a workspace admin for access.
          </div>
        )}

        {err && !forbidden && (
          <div style={{ padding: 12, borderRadius: 6, background: "var(--err-bg)", color: "var(--err)", fontSize: 13, marginBottom: 16 }}>
            {err}
          </div>
        )}

        <GuardList
          rows={items}
          getKey={row => row.id}
          loading={loading && items.length === 0}
          skeletonGap
          emptyState={err ? null : (
            <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>
              No {filter === "all" ? "" : FILTER_LABEL[filter].toLowerCase()} approvals.
            </div>
          )}
          wrap={rows => <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>{rows}</div>}
          renderRow={row => {
            const isExpanded = expandedId === row.id
            const state = approvalState(row)
            const isPending = state === "pending"
            return (
              <div
                key={row.id}
                id={`approval-${row.id}`}
                style={{
                  border: `1px solid ${highlight === row.id ? "var(--info)" : "var(--border)"}`,
                  borderRadius: 8,
                  background: "var(--surface)",
                  padding: 14,
                  boxShadow: highlight === row.id ? "0 0 0 3px var(--info-bg)" : undefined,
                }}
              >
                <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
                      <GuardBadge kind="status" value={state} label={STATE_LABEL[state] ?? state} />
                      <span style={{ fontFamily: "var(--font-mono, monospace)", fontSize: 12, color: "var(--text)" }}>
                        {row.rule_id}
                      </span>
                      {row.rule_pack && (
                        <span style={{ fontSize: 11, color: "var(--text-muted)" }}>({row.rule_pack})</span>
                      )}
                      {row.approval_type === "peer" && (
                        <span style={{ fontSize: 10, padding: "1px 5px", background: "var(--info-bg)", color: "var(--info)", borderRadius: 3, fontWeight: 700 }}>
                          PEER
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 13, color: "var(--text)", marginBottom: 6 }}>
                      {row.rule_message || "Guard rule requires approval."}
                    </div>
                    <div style={{ display: "flex", gap: 12, fontSize: 12, color: "var(--text-muted)", flexWrap: "wrap" }}>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                        {row.requester_agent_ident && <AgentAvatar agentId={row.requester_agent_ident} size={20} />}
                        <span>
                          <b style={{ color: "var(--text)" }}>{row.requester_agent_ident ? "Agent ID" : "who"}</b>: {row.requester_agent_ident ? (
                            <a href={`/agent-identity?tab=identities&id=${row.requester_agent_ident}`} onClick={e => e.stopPropagation()} style={{ color: "var(--accent-text)", fontFamily: "var(--font-mono, monospace)" }}>
                              {row.requester_agent_ident.slice(0, 10)}…
                            </a>
                          ) : requesterLabel(row)}
                        </span>
                      </span>
                      <span>
                        <b style={{ color: "var(--text)" }}>from</b>: {row.surface}
                      </span>
                      {row.tool_name && (
                        <span>
                          <b style={{ color: "var(--text)" }}>tool</b>: {row.tool_name}
                        </span>
                      )}
                      {row.source_run_id && (
                        <span>
                          <b style={{ color: "var(--text)" }}>run</b>: {row.source_run_id.slice(0, 8)}…
                        </span>
                      )}
                      <span>{timeAgo(row.created_at)}</span>
                      {isPending && canDecide && (() => {
                        const t = timeUntil(row.timeout_at)
                        return (
                          <span style={{ color: "var(--warn)" }}>
                            {t === "expired" ? "expired" : `expires in ${t}`}
                          </span>
                        )
                      })()}
                      {state === "used" && row.consumed_at && (
                        <span>
                          <b style={{ color: "var(--text)" }}>used</b>: {timeAgo(row.consumed_at)}
                        </span>
                      )}
                      {state === "revoked" && (
                        <span>
                          <b style={{ color: "var(--text)" }}>revoked by</b>: {row.revoked_by_email || "unknown"}
                          {row.revoked_at ? ` · ${timeAgo(row.revoked_at)}` : ""}
                        </span>
                      )}
                      {state === "expired" && (
                        <span style={{ color: "var(--text-muted)" }}>expired</span>
                      )}
                      {state === "approved" && (() => {
                        const t = timeUntil(row.timeout_at)
                        return <span>{t === "expired" ? "approval expired" : `usable once, expires in ${t}`}</span>
                      })()}
                      {!isPending && row.decided_by_email && (
                        <span>
                          <b style={{ color: "var(--text)" }}>decided by</b>: {row.decided_by_email}
                        </span>
                      )}
                      {row.latency_ms !== null && row.latency_ms !== undefined && row.status !== "pending" && (
                        <span>{Math.round(row.latency_ms / 1000)}s to decide</span>
                      )}
                    </div>
                  </div>
                  <button
                    onClick={() => setExpandedId(isExpanded ? null : row.id)}
                    style={{
                      background: "transparent",
                      border: "1px solid var(--border)",
                      borderRadius: 6,
                      padding: "4px 10px",
                      fontSize: 12,
                      color: "var(--text-muted)",
                      cursor: "pointer",
                    }}
                  >
                    {isExpanded ? "Hide" : "Snapshot"}
                  </button>
                </div>

                {isExpanded && (
                  <pre
                    style={{
                      marginTop: 12,
                      padding: 12,
                      background: "var(--surface-2)",
                      borderRadius: 6,
                      fontSize: 11,
                      color: "var(--text-muted)",
                      overflow: "auto",
                      maxHeight: 240,
                    }}
                  >
                    {JSON.stringify(row.tool_input, null, 2)}
                  </pre>
                )}

                {isPending && (() => {
                  const rejectDisabled = busyId === row.id || !(reasonMap[row.id] || "").trim()
                  return (
                  <div style={{ marginTop: 12, display: "flex", gap: 8, alignItems: "center" }}>
                    <input
                      type="text"
                      placeholder="Reason (required to reject)"
                      value={reasonMap[row.id] || ""}
                      onChange={e => setReasonMap(m => ({ ...m, [row.id]: e.target.value }))}
                      style={{
                        flex: 1,
                        padding: "6px 10px",
                        border: "1px solid var(--border)",
                        borderRadius: 6,
                        background: "var(--surface-2)",
                        color: "var(--text)",
                        fontSize: 12,
                      }}
                    />
                    <button
                      onClick={() => decide(row, "rejected")}
                      disabled={rejectDisabled}
                      title={rejectDisabled && busyId !== row.id ? "Enter a reason to reject" : ""}
                      style={{
                        padding: "6px 14px",
                        borderRadius: 6,
                        border: "1px solid var(--err)",
                        background: "transparent",
                        color: "var(--err)",
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: rejectDisabled ? "not-allowed" : "pointer",
                        opacity: rejectDisabled ? 0.5 : 1,
                      }}
                    >
                      Reject
                    </button>
                    <button
                      onClick={() => decide(row, "approved")}
                      disabled={busyId === row.id}
                      style={{
                        padding: "6px 14px",
                        borderRadius: 6,
                        border: "1px solid var(--ok)",
                        background: "var(--ok)",
                        color: "white",
                        fontSize: 12,
                        fontWeight: 600,
                        cursor: busyId === row.id ? "not-allowed" : "pointer",
                      }}
                    >
                      {busyId === row.id ? "…" : "Approve"}
                    </button>
                  </div>
                  )
                })()}

                {canDecide && canRevoke(row) && (
                  <RevokeControl requestId={row.id} busy={busyId === row.id} onRevoke={reason => revoke(row, reason)} />
                )}

                {state === "revoked" && row.revoked_reason && (
                  <div style={{ marginTop: 10, fontSize: 12, color: "var(--text-muted)", fontStyle: "italic" }}>
                    Revoked: “{row.revoked_reason}”
                  </div>
                )}

                {row.decided_reason && (
                  <div style={{ marginTop: 10, fontSize: 12, color: "var(--text-muted)", fontStyle: "italic" }}>
                    “{row.decided_reason}”
                  </div>
                )}
              </div>
            )
          }}
        />
      </GuardShell>
    </AppShell>
  )
}
