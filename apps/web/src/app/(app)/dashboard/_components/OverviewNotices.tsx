import type { CSSProperties } from "react"

const base: CSSProperties = {
  display: "flex", alignItems: "center", gap: 12, borderRadius: 10,
  padding: "10px 16px", marginBottom: 16, fontSize: 13, color: "var(--text)",
  background: "var(--warn-bg)", border: "1px solid var(--warn-bd)",
}

/** Shown when a refresh failed but earlier data is still displayed. */
export function StaleNotice({ lastUpdated, onRetry }: { lastUpdated: string; onRetry: () => void }) {
  return (
    <div role="status" data-testid="overview-stale" style={base}>
      <div style={{ flex: 1 }}>
        <strong>Data may be out of date.</strong>{" "}
        {lastUpdated ? `Showing the last successful update at ${lastUpdated}.` : "Showing the last successful update."}{" "}
        The latest refresh failed; nothing here should be read as current status.
      </div>
      <button className="btn btn-ghost" onClick={onRetry}>Retry</button>
    </div>
  )
}

/** Shown when the Guard sections could not be loaded (partial data). */
export function GuardUnavailableNotice() {
  return (
    <div role="status" data-testid="overview-guard-unavailable" style={base}>
      Guard status could not be loaded. Guard figures are unavailable, not zero, and protection status is unknown.
    </div>
  )
}
