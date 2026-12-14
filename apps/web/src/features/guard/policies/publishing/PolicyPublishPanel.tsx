"use client"

// Effective vs saved policy state (#2687 slice 3): which version is in effect,
// whether the saved policy has unpublished changes, publish with diff review,
// version history with rollback, and hook clients served an older policy.
import { useCallback, useEffect, useState } from "react"
import { useAuthFetch } from "@/hooks/useAuthFetch"
import { PolicyVersionError, policyVersions } from "@/lib/api/guard-policy-versions"
import type { PolicyClientSync, PolicyDiff, PolicyPublishState } from "@/lib/api/guard-policy-versions"
import { DirectModeBanner, PolicyStages } from "./PolicyStages"
import { PublishReviewModal } from "./PublishReviewModal"
import { VersionHistory } from "./VersionHistory"

function StatusPill({ tone, children }: { tone: "ok" | "warn" | "muted"; children: React.ReactNode }) {
  const colors = {
    ok: ["var(--success-bg, #f0fdf4)", "var(--success, #15803d)"],
    warn: ["var(--warn-bg, #fffbeb)", "var(--warn, #b45309)"],
    muted: ["var(--surface-2)", "var(--text-muted)"],
  }[tone]
  return (
    <span style={{ fontSize: 11.5, fontWeight: 600, padding: "2px 8px", borderRadius: 12, background: colors[0], color: colors[1] }}>
      {children}
    </span>
  )
}

// Auto-provisioned identities are named "<sign-in user id> (auto)", which means
// nothing to an admin: show the owner's email instead and keep a short hint.
const AUTO_IDENTITY = /^user_[A-Za-z0-9]+ \(auto\)$/

function clientName(c: PolicyClientSync): { primary: string; secondary: string | null } {
  const auto = !!c.label && AUTO_IDENTITY.test(c.label)
  if (c.owner_email) return { primary: c.owner_email, secondary: auto ? "auto token" : c.label }
  if (auto) return { primary: "Unknown member", secondary: "auto token" }
  return { primary: c.label ?? c.client_key, secondary: null }
}

function ClientList({ clients }: { clients: PolicyClientSync[] }) {
  if (clients.length === 0) {
    return (
      <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: 0 }}>
        No hook client has synced policy yet. Clients appear after <code>conduct guard sync</code> with an agent token.
      </p>
    )
  }
  return (
    <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
      {clients.map((c) => (
        <li key={c.client_key} style={{ display: "flex", gap: 10, padding: "5px 0", borderTop: "1px solid var(--border)", fontSize: 12.5, flexWrap: "wrap" }}>
          <span style={{ minWidth: 160 }}>
            {clientName(c).primary}
            {clientName(c).secondary && (
              <span style={{ color: "var(--text-muted)", marginLeft: 6 }}>({clientName(c).secondary})</span>
            )}
          </span>
          <StatusPill tone={c.status === "current" ? "ok" : "warn"}>
            {c.status === "current" ? "up to date" : "out of date"}
          </StatusPill>
          <span style={{ color: "var(--text-muted)" }}>
            {c.policy_version ? `served v${c.policy_version}` : "served before versioning"} · last sync {new Date(c.synced_at).toLocaleString()}
          </span>
        </li>
      ))}
    </ul>
  )
}

export function PolicyPublishPanel({
  workspaceId,
  canPublish,
  canEdit = false,
  refreshToken,
  onDraftDiscarded,
}: {
  workspaceId: string | null
  canPublish: boolean
  /** guard.policies.edit: may discard the draft. */
  canEdit?: boolean
  /** Called after the draft is discarded so the rules list reloads. */
  onDraftDiscarded?: () => void
  /** Changes whenever the policy list is edited, so the draft state reloads. */
  refreshToken: unknown
}) {
  const { authFetch } = useAuthFetch()
  const [state, setState] = useState<PolicyPublishState | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<{ status: number; message: string } | null>(null)
  const [reviewing, setReviewing] = useState(false)
  const [panel, setPanel] = useState<"none" | "history" | "clients">("none")
  const [historyToken, setHistoryToken] = useState(0)
  const [notice, setNotice] = useState<string | null>(null)
  const [draftDiff, setDraftDiff] = useState<PolicyDiff | null>(null)

  const load = useCallback(async () => {
    if (!workspaceId) return
    setLoading(true)
    setError(null)
    try {
      const next = await policyVersions.state(authFetch, workspaceId)
      setState(next)
      setDraftDiff(null)
      if (next.mode === "reviewed" && next.draft_has_changes) {
        // Summary counts for the Draft stage; the review modal reloads it.
        policyVersions.draftDiff(authFetch, workspaceId)
          .then((d) => setDraftDiff(d?.diff?.counts ? d.diff : null))
          .catch(() => setDraftDiff(null))
      }
    } catch (e) {
      const status = e instanceof PolicyVersionError ? e.status : 0
      setError({ status, message: e instanceof Error ? e.message : "Could not load policy version state." })
    } finally {
      setLoading(false)
    }
  }, [authFetch, workspaceId])

  useEffect(() => { void load() }, [load, refreshToken])

  function changed(message: string) {
    setNotice(message)
    setHistoryToken((t) => t + 1)
    void load()
  }

  if (!workspaceId) return null
  const box: React.CSSProperties = { padding: "14px 16px", marginBottom: 16 }

  if (loading && !state) {
    return <div className="card" style={{ ...box, fontSize: 13, color: "var(--text-muted)" }}>Loading policy version…</div>
  }
  if (error) {
    return (
      <div className="card" role="alert" style={{ ...box, fontSize: 13 }}>
        {error.status === 403
          ? "You do not have access to policy version state."
          : <>Could not load policy version state: {error.message}{" "}
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => void load()}>Retry</button></>}
      </div>
    )
  }
  if (!state) return null

  const reviewed = state.mode === "reviewed"
  const toggle = (p: "history" | "clients") => setPanel(panel === p ? "none" : p)
  const review = () => { setNotice(null); setReviewing(true) }
  const failed = (e: unknown) => setNotice(e instanceof Error ? e.message : "That did not work. Try again.")
  const discardDraft = async () => {
    try {
      const r = await policyVersions.discardDraft(authFetch, workspaceId, {
        base_version: state.base_version, draft_hash: state.draft_hash,
      })
      changed(r.matches_published
        ? `Draft discarded. The saved policy matches version ${state.published?.version} again.`
        : `Draft discarded, but ${r.remaining_changes} difference(s) remain. Review them before publishing.`)
      onDraftDiscarded?.()
    } catch (e) { failed(e) }
  }
  const undoPublish = async () => {
    const live = state.published?.version ?? 0
    try {
      const r = await policyVersions.rollback(authFetch, workspaceId, live - 1, {
        base_version: live, note: `Undo version ${live}`,
      })
      changed(`Version ${r.version.version} published (copy of version ${live - 1}). Clients pick it up on their next sync.`)
    } catch (e) { failed(e) }
  }

  return (
    <div className="card" style={box} data-testid="policy-publish-panel">
      {reviewed
        ? <PolicyStages state={state} diff={draftDiff} canPublish={canPublish} canEdit={canEdit} onReview={review}
            onShowClients={() => toggle("clients")} onShowHistory={() => toggle("history")}
            onDiscard={discardDraft} onUndo={undoPublish} />
        : <DirectModeBanner canPublish={canPublish} onEnable={review} />}

      {notice && <p role="status" style={{ fontSize: 12.5, color: "var(--success, #15803d)", margin: "8px 0 0" }}>{notice}</p>}

      {panel === "clients" && <div style={{ marginTop: 10 }}><ClientList clients={state.clients} /></div>}
      {panel === "history" && (
        <div style={{ marginTop: 10 }}>
          <VersionHistory workspaceId={workspaceId} canPublish={canPublish} refreshToken={historyToken}
            onChanged={() => changed("Rollback published. Hook clients pick it up on their next sync.")} />
        </div>
      )}

      {reviewing && (
        <PublishReviewModal workspaceId={workspaceId} onClose={() => setReviewing(false)}
          onPublished={(v) => { setReviewing(false); changed(`Version ${v} published. Hook clients pick it up on their next sync.`) }} />
      )}
    </div>
  )
}
