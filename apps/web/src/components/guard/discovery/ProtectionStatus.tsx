"use client"

import { discoveryLabel, discoveryTime, type DiscoveryAgent, type GuidedStep, type Protection } from "@/lib/discovery"

/** Short label for one of the three states; "stale" means different things per state. */
export function protectionLabel(kind: keyof Protection, state: string | undefined): string {
  if (!state) return "Not reported"
  if (state === "stale") return kind === "configured" ? "Stale scan" : kind === "observed" ? "Activity not recent" : "Verification expired"
  return discoveryLabel(state)
}

/** Verified column cell. Older APIs omit `protection`; never imply verification then. */
export function VerifiedCell({ agent }: { agent: DiscoveryAgent }) {
  const verified = agent.protection?.verified
  if (!verified) return <span className="text-stone-500">Not reported</span>
  return <>
    {protectionLabel("verified", verified.state)}
    {verified.verified_at && <div className="text-xs text-stone-500">{discoveryTime(verified.verified_at)}</div>}
  </>
}

function Row({ title, state, when, proves, children }: {
  title: string; state: string; when?: string | null; proves?: string | null; children?: React.ReactNode
}) {
  return <li className="py-3">
    <div className="flex items-baseline justify-between gap-3">
      <strong className="text-sm">{title}</strong>
      <span className="text-sm">{state}</span>
    </div>
    {when !== undefined && <div className="text-xs text-stone-500">{discoveryTime(when)}</div>}
    {proves && <p className="mt-1 text-xs text-stone-500">{proves}</p>}
    {children}
  </li>
}

export function ProtectionStatus({ protection }: { protection?: Protection }) {
  if (!protection) {
    return <section aria-label="Protection status" className="mt-6 border-t border-stone-200 pt-4">
      <h3 className="text-sm font-semibold">Protection status</h3>
      <p className="mt-2 text-sm text-stone-500">This API does not report verification. Upgrade the Conduct API to see configured, observed and verified separately.</p>
    </section>
  }
  const { configured, observed, verified } = protection
  const surfaces = (["hooks", "mcp", "gateway"] as const).filter(name => configured[name]).join(", ")
  return <section aria-label="Protection status" className="mt-6 border-t border-stone-200 pt-4">
    <h3 className="text-sm font-semibold">Protection status</h3>
    <p className="mt-1 text-xs text-stone-500">Three separate states. Only a passed verification shows enforcement, and only for that time.</p>
    <ul className="mt-2 divide-y divide-stone-200">
      <Row title="Configured" state={protectionLabel("configured", configured.state) + (surfaces ? ` (${surfaces})` : "")}
        when={configured.reported_at} proves={configured.proves}/>
      <Row title="Observed" state={protectionLabel("observed", observed.state)} when={observed.last_observed_at} proves={observed.proves}/>
      <Row title="Verified (synthetic test)" state={protectionLabel("verified", verified.state)}
        when={verified.verified_at ?? null} proves={verified.proves ?? verified.reason}>
        {verified.rule_id && <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
          <dt>Rule</dt><dd className="font-mono">{verified.rule_id}</dd>
          <dt>Policy hash</dt><dd className="break-all font-mono">{verified.policy_hash ?? "Not recorded"}</dd>
          <dt>Identity</dt><dd>{verified.identity?.kind === "agent_identity" ? `Agent identity ${verified.identity.agent_identity_id}` : "User credential"}</dd>
          <dt>Events</dt><dd className="flex flex-wrap gap-2">
            {verified.allow_event_id && <a className="underline" href={`/logs/guard?id=${encodeURIComponent(verified.allow_event_id)}`}>Allowed read</a>}
            {verified.block_event_id && <a className="underline" href={`/logs/guard?id=${encodeURIComponent(verified.block_event_id)}`}>Blocked canary</a>}
          </dd>
        </dl>}
        {verified.next_command && <code className="mt-2 block break-all bg-stone-100 p-2 text-xs">{verified.next_command}</code>}
      </Row>
    </ul>
  </section>
}

export function GuidedSteps({ steps }: { steps?: GuidedStep[] }) {
  if (!steps?.length) return null
  return <ol aria-label="Guided setup" className="mt-3 list-decimal space-y-2 pl-5 text-sm">
    {steps.map(step => <li key={step.command}>
      <code className="break-all bg-stone-100 px-1 text-xs">{step.command}</code>
      <div className="text-xs text-stone-500">{step.description}</div>
    </li>)}
  </ol>
}
