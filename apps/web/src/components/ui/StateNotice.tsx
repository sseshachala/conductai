import type { ReactNode } from "react"

// Shared state catalogue component (E01-S06). One look and one set of
// accessibility semantics for every non-happy-path state.

export type ConsoleState = "loading" | "empty" | "validation" | "partial" | "denied" | "offline" | "stale" | "failure"

const TONE: Record<ConsoleState, { color: string; bg: string; bd: string; role: "status" | "alert" }> = {
  loading:    { color: "var(--text-muted)", bg: "var(--surface-2)", bd: "var(--border)", role: "status" },
  empty:      { color: "var(--text-muted)", bg: "var(--surface-2)", bd: "var(--border)", role: "status" },
  validation: { color: "var(--warn)", bg: "var(--warn-bg)", bd: "var(--warn-bd)", role: "alert" },
  partial:    { color: "var(--warn)", bg: "var(--warn-bg)", bd: "var(--warn-bd)", role: "status" },
  denied:     { color: "var(--text-muted)", bg: "var(--surface-2)", bd: "var(--border)", role: "status" },
  offline:    { color: "var(--warn)", bg: "var(--warn-bg)", bd: "var(--warn-bd)", role: "alert" },
  stale:      { color: "var(--warn)", bg: "var(--warn-bg)", bd: "var(--warn-bd)", role: "status" },
  failure:    { color: "var(--err)", bg: "var(--err-bg)", bd: "var(--err)", role: "alert" },
}

export const STATE_LABEL: Record<ConsoleState, string> = {
  loading: "Loading", empty: "Nothing here yet", validation: "Check your input", partial: "Partial data",
  denied: "Access restricted", offline: "Offline", stale: "Out of date", failure: "Something went wrong",
}

export interface StateNoticeProps {
  state: ConsoleState
  title?: string
  children?: ReactNode
  onRetry?: () => void
  action?: { label: string; href: string }
}

export function StateNotice({ state, title, children, onRetry, action }: StateNoticeProps) {
  const t = TONE[state]
  return (
    <div
      role={t.role}
      aria-busy={state === "loading" || undefined}
      data-state={state}
      style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12, borderRadius: 10, padding: "10px 16px", marginBottom: 16, fontSize: 13, color: "var(--text)", background: t.bg, border: `1px solid ${t.bd}` }}
    >
      <div style={{ flex: "1 1 220px", minWidth: 0 }}>
        <strong style={{ color: t.color }}>{title ?? STATE_LABEL[state]}</strong>
        {children && <div style={{ marginTop: 2 }}>{children}</div>}
      </div>
      {action && <a href={action.href} style={{ fontSize: 12, fontWeight: 600, color: "var(--accent-text)" }}>{action.label}</a>}
      {onRetry && <button type="button" className="btn btn-ghost" onClick={onRetry}>Retry</button>}
    </div>
  )
}
