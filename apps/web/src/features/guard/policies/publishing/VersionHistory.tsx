"use client"

import { useCallback, useEffect, useState } from "react"
import { useAuthFetch } from "@/hooks/useAuthFetch"
import { policyVersions } from "@/lib/api/guard-policy-versions"
import type { PolicyVersion } from "@/lib/api/guard-policy-versions"

function describe(v: PolicyVersion): string {
  const c = v.diff_summary?.counts
  if (v.diff_summary?.initial) return "first version"
  const counts = c ? `${c.added} added, ${c.removed} removed, ${c.changed} changed` : ""
  return v.source === "rollback" ? `rollback to version ${v.rolled_back_from}; ${counts}` : counts
}

export function VersionHistory({
  workspaceId,
  canPublish,
  refreshToken,
  onChanged,
}: {
  workspaceId: string
  canPublish: boolean
  refreshToken: number
  onChanged: () => void
}) {
  const { authFetch } = useAuthFetch()
  const [rows, setRows] = useState<PolicyVersion[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setError(null)
    try {
      setRows(await policyVersions.list(authFetch, workspaceId))
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load version history.")
    }
  }, [authFetch, workspaceId])

  useEffect(() => { void load() }, [load, refreshToken])

  async function rollback(target: number, current: number) {
    setBusy(true)
    setError(null)
    try {
      await policyVersions.rollback(authFetch, workspaceId, target, { base_version: current })
      setConfirm(null)
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : "Rollback failed.")
      void load()
    } finally {
      setBusy(false)
    }
  }

  if (error && !rows) return <p role="alert" style={{ fontSize: 12.5, color: "var(--err)" }}>{error}</p>
  if (!rows) return <p style={{ fontSize: 12.5, color: "var(--text-muted)" }}>Loading history…</p>
  if (rows.length === 0) return <p style={{ fontSize: 12.5, color: "var(--text-muted)" }}>No published versions yet.</p>

  const current = rows[0].version
  return (
    <div>
      {error && <p role="alert" style={{ fontSize: 12.5, color: "var(--err)" }}>{error}</p>}
      <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
        {rows.map((v) => (
          <li key={v.version} style={{ display: "flex", gap: 10, alignItems: "baseline", padding: "6px 0", borderTop: "1px solid var(--border)", fontSize: 12.5, flexWrap: "wrap" }}>
            <strong style={{ minWidth: 34 }}>v{v.version}</strong>
            {v.version === current && <span className="badge" style={{ fontSize: 10.5 }}>in effect</span>}
            <span style={{ color: "var(--text-muted)" }}>
              {new Date(v.published_at).toLocaleString()} by {v.published_by_email ?? v.published_by}
            </span>
            <span>{describe(v)}</span>
            {v.note && <span style={{ color: "var(--text-muted)", fontStyle: "italic" }}>“{v.note}”</span>}
            {canPublish && v.version !== current && (
              <span style={{ marginLeft: "auto" }}>
                {confirm === v.version ? (
                  <>
                    <button type="button" className="btn btn-sm" disabled={busy}
                      onClick={() => void rollback(v.version, current)}>
                      {busy ? "Rolling back…" : `Publish v${v.version} as v${current + 1}`}
                    </button>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => setConfirm(null)}>Cancel</button>
                  </>
                ) : (
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => setConfirm(v.version)}>Roll back</button>
                )}
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
