// Overview protection status and recommended actions (E01-S06).
// Pure, so it is unit-testable. Principle: the Overview never claims "protected".
// Failed, partial, stale or empty data resolves to an explicit non-protected state.

import type { OverviewState } from "@/app/(app)/dashboard/_components/dashboardState"

export type ProtectionStatus =
  | "loading"       // first fetch in flight
  | "unknown"       // data failed to load, or Guard could not be queried
  | "stale"         // earlier data shown; the latest refresh failed
  | "not_enrolled"  // loaded, but no agents or no synced machines
  | "reporting"     // Guard is reporting activity (not a coverage guarantee)

export interface ProtectionInput {
  viewState: OverviewState
  guardLoading: boolean
  guardUnavailable: boolean
  /** null = not yet known. true = at least one machine synced. */
  guardSynced: boolean | null
}

export function protectionStatus(i: ProtectionInput): ProtectionStatus {
  if (i.viewState === "loading" || (i.guardLoading && i.viewState !== "unavailable")) return "loading"
  if (i.viewState === "unavailable" || i.guardUnavailable) return "unknown"
  if (i.viewState === "stale") return "stale"
  if (i.viewState === "empty" || i.guardSynced === false) return "not_enrolled"
  if (i.guardSynced === null) return "unknown"
  return "reporting"
}

export const PROTECTION_COPY: Record<ProtectionStatus, { title: string; detail: string }> = {
  loading: { title: "Checking Guard status", detail: "Protection status is not known until loading finishes." },
  unknown: { title: "Protection status unknown", detail: "Some data could not be loaded. Absence of findings here is not evidence of protection." },
  stale: { title: "Protection status may be out of date", detail: "The latest refresh failed. Figures show the last successful update." },
  not_enrolled: { title: "No agents or machines reporting", detail: "Nothing is enrolled yet, so no coverage can be claimed. Connect a machine to start." },
  reporting: { title: "Guard is reporting activity", detail: "This does not guarantee every agent is covered. Check Discover for unmanaged agents." },
}

export interface RecommendedAction {
  id: string
  label: string
  /** Always an existing console route (verified by test). */
  href: string
  tone: "err" | "warn" | "info"
}

export interface ActionInput {
  status: ProtectionStatus
  needsAttention: number
  policyBlocksToday: number | undefined
  developersNearLimit: number
  agentCount: number
}

/** Actions are derived only from loaded counts. Unknown data yields no count-based actions. */
export function recommendedActions(i: ActionInput): RecommendedAction[] {
  const out: RecommendedAction[] = []
  const known = i.status === "reporting" || i.status === "stale" || i.status === "not_enrolled"
  if (known && i.needsAttention > 0) out.push({ id: "attention", label: `Review ${i.needsAttention} run${i.needsAttention === 1 ? "" : "s"} needing attention`, href: "/runs?filter=waiting", tone: "warn" })
  if (known && (i.policyBlocksToday ?? 0) > 0) out.push({ id: "blocks", label: `Investigate ${i.policyBlocksToday} policy block${i.policyBlocksToday === 1 ? "" : "s"} today`, href: "/theguard/activity", tone: "err" })
  if (known && i.developersNearLimit > 0) out.push({ id: "spend", label: `${i.developersNearLimit} developer${i.developersNearLimit === 1 ? "" : "s"} near spend limit`, href: "/theguard/spend", tone: "warn" })
  if (i.status === "not_enrolled") {
    out.push({ id: "connect", label: "Connect a machine to Guard", href: "/theguard/connections/sync", tone: "info" })
    if (i.agentCount === 0) out.push({ id: "playbook", label: "Install a starter playbook", href: "/packs", tone: "info" })
  }
  if (i.status === "unknown" || i.status === "stale") out.push({ id: "discover", label: "Check discovered agents", href: "/theguard/discovery", tone: "info" })
  if (i.status === "reporting") out.push({ id: "evidence", label: "View compliance evidence", href: "/theguard/compliance", tone: "info" })
  return out
}
