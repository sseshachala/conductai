"use client"

import { useCallback, useEffect, useState } from "react"
import { useAuthFetch } from "@/hooks/useAuthFetch"
import { PolicyVersionError, policyVersions } from "@/lib/api/guard-policy-versions"
import type { PolicyDraftDiff } from "@/lib/api/guard-policy-versions"
import { DiffView } from "./DiffView"

const NOTE_MAX = 1000

export function PublishReviewModal({
  workspaceId,
  onClose,
  onPublished,
}: {
  workspaceId: string
  onClose: () => void
  onPublished: (version: number) => void
}) {
  const { authFetch } = useAuthFetch()
  const [diff, setDiff] = useState<PolicyDraftDiff | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [note, setNote] = useState("")
  const [publishing, setPublishing] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    setConflict(false)
    try {
      setDiff(await policyVersions.draftDiff(authFetch, workspaceId))
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the diff.")
    } finally {
      setLoading(false)
    }
  }, [authFetch, workspaceId])

  useEffect(() => { void load() }, [load])

  async function publish() {
    if (!diff) return
    setPublishing(true)
    setError(null)
    try {
      const result = await policyVersions.publish(authFetch, workspaceId, {
        base_version: diff.base_version,
        draft_hash: diff.draft_hash,
        note: note.trim() || undefined,
      })
      onPublished(result.version.version)
    } catch (e) {
      if (e instanceof PolicyVersionError && e.status === 409) setConflict(e.code !== "no_changes")
      setError(e instanceof Error ? e.message : "Publish failed.")
    } finally {
      setPublishing(false)
    }
  }

  const canSubmit = !!diff && (diff.has_changes || diff.mode === "direct") && !publishing && !conflict

  return (
    <div role="dialog" aria-modal="true" aria-labelledby="publish-review-title"
      style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,.35)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 50 }}>
      <div className="card" style={{ width: "min(720px, 92vw)", maxHeight: "86vh", overflow: "auto", padding: 20 }}>
        <h2 id="publish-review-title" style={{ fontSize: 15, fontWeight: 700, margin: "0 0 4px" }}>
          Review and publish policy
        </h2>
        {diff && (
          <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: "0 0 14px" }}>
            {diff.mode === "direct"
              ? "Publishing version 1 turns on reviewed publishing for this workspace."
              : `Compared with published version ${diff.base_version}. Publishing creates version ${diff.base_version + 1}.`}
          </p>
        )}

        {loading && <p style={{ fontSize: 13, color: "var(--text-muted)" }}>Loading diff…</p>}
        {!loading && diff && <DiffView diff={diff.diff} />}
        {!loading && diff && !diff.has_changes && diff.mode === "reviewed" && (
          <p style={{ fontSize: 12.5, color: "var(--text-muted)" }}>The saved policy matches the published version.</p>
        )}

        {error && (
          <div role="alert" style={{ marginTop: 12, borderRadius: 8, border: "1px solid var(--err-bd)", background: "var(--err-bg)", padding: "8px 12px", fontSize: 12.5, color: "var(--err)" }}>
            {error}
            {conflict && (
              <button type="button" className="btn btn-ghost btn-sm" style={{ marginLeft: 8 }} onClick={() => void load()}>
                Reload diff
              </button>
            )}
          </div>
        )}

        <label style={{ display: "block", marginTop: 14, fontSize: 12, fontWeight: 600 }}>
          Change note (optional)
          <textarea value={note} maxLength={NOTE_MAX} onChange={(e) => setNote(e.target.value)} rows={2}
            placeholder="Why this change? Do not paste secrets."
            style={{ display: "block", width: "100%", marginTop: 4, fontSize: 12.5, padding: 8, borderRadius: 6, border: "1px solid var(--border)", background: "var(--surface)" }} />
        </label>

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 14 }}>
          <button type="button" className="btn btn-sm" onClick={onClose} disabled={publishing}>Cancel</button>
          <button type="button" className="btn btn-primary btn-sm" onClick={() => void publish()} disabled={!canSubmit}>
            {publishing ? "Publishing…" : diff ? `Publish version ${diff.base_version + 1}` : "Publish"}
          </button>
        </div>
      </div>
    </div>
  )
}
