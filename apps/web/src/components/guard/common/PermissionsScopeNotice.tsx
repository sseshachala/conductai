"use client"

interface PermissionsScopeNoticeProps {
  loading: boolean
  error: boolean
  canViewAll: boolean
  onRetry: () => void
  /** Copy for the successfully-loaded, lacks-permission case. */
  scopedMessage?: string
  padding?: string
}

export const PERMISSIONS_ERROR_MESSAGE = "Couldn't load your permissions. Some views may be hidden."
export const OWN_ACTIVITY_MESSAGE = "You can view your own activity only. Contact your admin to request broader access."

const boxStyle = (padding: string) => ({
  borderRadius: 8,
  border: "1px solid var(--warn-bd)",
  background: "var(--warn-bg)",
  padding,
  fontSize: 12,
  color: "var(--warn)",
  marginBottom: 16,
})

/**
 * Distinguishes "permissions failed to load" from "permissions loaded and
 * lack view_all". The scoped message is only shown for the latter.
 */
export function PermissionsScopeNotice({
  loading, error, canViewAll, onRetry,
  scopedMessage = OWN_ACTIVITY_MESSAGE, padding = "8px 16px",
}: PermissionsScopeNoticeProps) {
  if (loading) return null
  if (error) {
    return (
      <div role="alert" style={{ ...boxStyle(padding), display: "flex", alignItems: "center", gap: 12 }}>
        <span>{PERMISSIONS_ERROR_MESSAGE}</span>
        <button
          type="button"
          onClick={onRetry}
          style={{ marginLeft: "auto", fontSize: 12, fontWeight: 600, color: "var(--warn)", background: "transparent", border: "1px solid var(--warn-bd)", borderRadius: 6, padding: "2px 10px", cursor: "pointer" }}
        >
          Retry
        </button>
      </div>
    )
  }
  if (canViewAll) return null
  return <div style={boxStyle(padding)}>{scopedMessage}</div>
}
