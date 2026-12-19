import Link from "next/link"
import { StateNotice, type ConsoleState } from "@/components/ui/StateNotice"
import { PROTECTION_COPY, type ProtectionStatus, type RecommendedAction } from "@/lib/navigation/overviewProtection"

const STATE_FOR: Record<ProtectionStatus, ConsoleState> = {
  loading: "loading", unknown: "partial", stale: "stale", not_enrolled: "empty", reporting: "empty",
}

/** Honest protection status. Never renders "protected"; "reporting" is the best case. */
export function ProtectionBanner({ status, actions }: { status: ProtectionStatus; actions: RecommendedAction[] }) {
  const copy = PROTECTION_COPY[status]
  return (
    <section aria-label="Protection status" data-testid="protection-status" data-status={status} style={{ marginBottom: 8 }}>
      <StateNotice state={STATE_FOR[status]} title={copy.title}>{copy.detail}</StateNotice>
      {actions.length > 0 && (
        <ul aria-label="Recommended actions" style={{ listStyle: "none", margin: "0 0 16px", padding: 0, display: "flex", flexWrap: "wrap", gap: 8 }}>
          {actions.map(a => (
            <li key={a.id}>
              <Link href={a.href} className="btn btn-ghost" style={{ textDecoration: "none" }}>{a.label} →</Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
