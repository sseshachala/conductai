// Explicit Overview data states (E01-S06). Pure so it can be unit-tested.
// Principle: absence of data or a failed refresh must never read as "all good".

export type OverviewState =
  | "loading"      // first fetch in flight, nothing to show
  | "unavailable"  // fetch failed and there is no prior data
  | "empty"        // loaded, but no agents/runs yet
  | "stale"        // showing earlier data; latest refresh failed
  | "ready"

export function overviewState(input: {
  loading: boolean
  error: string | null
  hasData: boolean
  agentCount: number
}): OverviewState {
  if (!input.hasData) {
    if (input.error) return "unavailable"
    return input.loading ? "loading" : "empty"
  }
  if (input.error) return "stale"
  return input.agentCount === 0 ? "empty" : "ready"
}

/** Copy for the "needs attention" empty case. Never claims safety when data is stale or partial. */
export function attentionEmptyCopy(state: OverviewState, guardUnavailable: boolean): string {
  if (state === "stale") return "No runs needed attention in the last successful update. Refresh failed, so this may be out of date."
  if (guardUnavailable) return "No runs need attention. Guard status could not be loaded, so this is not a protection check."
  return "No runs currently need attention."
}
