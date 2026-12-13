"use client"

// Revoke an approved-but-unused Guard approval (#2687). The API requires a
// reason; it is stored on the request and shown as "revoked by ... : reason".

import { useState } from "react"

export function RevokeControl({
  requestId,
  busy,
  onRevoke,
}: {
  requestId: string
  busy: boolean
  onRevoke: (reason: string) => void
}) {
  const [reason, setReason] = useState("")
  const trimmed = reason.trim()
  const disabled = busy || !trimmed
  return (
    <div style={{ marginTop: 12, display: "flex", gap: 8, alignItems: "center" }}>
      <input
        type="text"
        aria-label={`Revoke reason for ${requestId}`}
        placeholder="Reason (required to revoke)"
        value={reason}
        maxLength={2000}
        onChange={e => setReason(e.target.value)}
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
        type="button"
        onClick={() => onRevoke(trimmed)}
        disabled={disabled}
        title={disabled && !busy ? "Enter a reason to revoke" : "Revoke this approval before it is used"}
        style={{
          padding: "6px 14px",
          borderRadius: 6,
          border: "1px solid var(--err)",
          background: "transparent",
          color: "var(--err)",
          fontSize: 12,
          fontWeight: 600,
          cursor: disabled ? "not-allowed" : "pointer",
          opacity: disabled ? 0.5 : 1,
        }}
      >
        {busy ? "…" : "Revoke"}
      </button>
    </div>
  )
}
