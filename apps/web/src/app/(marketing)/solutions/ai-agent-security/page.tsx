import Link from "next/link"
import { DecisionCard } from "@/components/marketing/facelift/DecisionCard"

export const metadata = {
  title: "AI Agent Security Pilot — Get your first agent ready for production | Conduct",
  description:
    "A four-week pilot with Conduct Guard: map one agent's access, agree which actions run, require approval, or are blocked, and validate the policy decisions in staging with your team.",
}

// Email contact flow (as on /book-demo), with the topic and the
// questions we need answered prefilled.
const PILOT_MAILTO = `mailto:hello@conductai.ai?subject=${encodeURIComponent(
  "AI Agent Security Pilot",
)}&body=${encodeURIComponent(
  [
    "Tell us about the agent you want to take to production:",
    "",
    "1. What does the agent do?",
    "",
    "2. What can it access or change (tools, credentials, environments)?",
    "",
    "3. What is holding up approval today?",
    "",
  ].join("\n"),
)}`

const WEEKS = [
  {
    week: "Week 1",
    title: "Map",
    body: "Map the agent's identity, credentials, tools, and sensitive actions.",
  },
  {
    week: "Week 2",
    title: "Agree",
    body: "Agree which actions can run, require approval, or must be blocked.",
  },
  {
    week: "Week 3",
    title: "Configure and validate",
    body: "Configure Guard on a supported execution path and validate the agreed policy decisions in staging.",
  },
  {
    week: "Week 4",
    title: "Hand over",
    body: "Hand over the access map, policy decisions, validation evidence, and a production readiness recommendation.",
  },
]

const DELIVERABLES = [
  "Access map — the agent's identity, credentials, tools, and sensitive actions",
  "Policy decisions — which actions run, which require approval, which are blocked",
  "Validation evidence — Guard's recorded decisions from staging, in the hash-chained audit trail",
  "Production readiness recommendation — what is ready, and what still needs work",
]

const EXECUTION_PATHS = [
  { label: "CLI hook", detail: "Claude Code, Cursor, Codex, Copilot" },
  { label: "LLM proxy", detail: "Drop-in base URL in front of your model provider" },
  { label: "MCP", detail: "Tool invocations checked before they reach the server" },
]

export default function AiAgentSecurityPage() {
  return (
    <div className="min-h-screen bg-white">
      <main className="max-w-5xl mx-auto px-4 sm:px-6">

        {/* Hero */}
        <section className="pt-12 sm:pt-20 pb-12 sm:pb-16 text-center">
          <p className="text-xs font-mono font-bold uppercase tracking-widest text-stone-400 mb-4">
            AI Agent Security Pilot
          </p>
          <h1 className="text-4xl sm:text-5xl font-black tracking-tight text-stone-900 leading-[1.05] mb-6">
            Get your first AI agent ready for production.
          </h1>
          <p className="text-base sm:text-lg text-stone-500 max-w-2xl mx-auto leading-relaxed mb-10">
            Bring one agent workflow your platform and security teams need to approve. In a four-week
            pilot, we map what it can access, configure controls with Conduct Guard, and validate the
            results with your team.
          </p>
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-center gap-3">
            <a
              href={PILOT_MAILTO}
              className="rounded-xl bg-stone-900 text-white px-7 py-3.5 text-base font-semibold hover:bg-stone-700 transition-colors text-center min-h-[48px] flex items-center justify-center"
            >
              Scope a Security Pilot
            </a>
            <Link
              href="/guard"
              className="rounded-xl border border-stone-200 bg-white text-stone-700 px-7 py-3.5 text-base font-semibold hover:bg-stone-50 transition-colors text-center min-h-[48px] flex items-center justify-center"
            >
              See Guard in Action
            </Link>
          </div>
        </section>

        {/* Four weeks */}
        <section className="pt-12 sm:pt-16 mb-16 sm:mb-20">
          <h2 className="text-2xl sm:text-3xl font-bold text-stone-900 tracking-tight mb-3">Four weeks, one agent.</h2>
          <p className="text-stone-500 text-sm sm:text-base leading-relaxed mb-8 sm:mb-10 max-w-2xl">
            Your platform and security teams stay involved at every step. Each week ends with something
            they can review.
          </p>
          <ol className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {WEEKS.map((w) => (
              <li key={w.week} className="border border-stone-200 rounded-xl p-5 bg-white">
                <p className="text-[10px] font-mono font-bold uppercase tracking-widest text-stone-400 mb-2">
                  {w.week}
                </p>
                <p className="font-bold text-stone-900 mb-2">{w.title}</p>
                <p className="text-sm text-stone-500 leading-relaxed">{w.body}</p>
              </li>
            ))}
          </ol>
        </section>

        {/* Example decisions */}
        <section className="mb-16 sm:mb-20">
          <h2 className="text-2xl sm:text-3xl font-bold text-stone-900 tracking-tight mb-3">
            What the agreed policy looks like at runtime.
          </h2>
          <p className="text-stone-500 text-sm sm:text-base leading-relaxed mb-3 max-w-2xl">
            Guard checks each sensitive action before it executes and records the decision. A deployment
            agent, for example:
          </p>
          <p className="text-[10px] font-mono font-bold uppercase tracking-widest text-stone-400 mb-6">
            Example policy decisions
          </p>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <DecisionCard
              agent="claude-code / deploy-agent"
              action="inspect"
              resource="staging/payments-api"
              policy="production-change-v4"
              decision="ALLOW"
              reason="Read-only inspection of staging is within policy."
            />
            <DecisionCard
              agent="claude-code / deploy-agent"
              action="deploy_production"
              resource="payments-api"
              policy="production-change-v4"
              decision="APPROVE"
              reason="Production deployments pause for human approval before they execute."
            />
            <DecisionCard
              agent="claude-code / deploy-agent"
              action="read_secret"
              resource="prod/payments-api"
              policy="secret-access"
              decision="BLOCK"
              reason="Agents may not read production secrets."
            />
          </div>
        </section>

        {/* Deliverables + scope */}
        <section className="mb-16 sm:mb-20 grid lg:grid-cols-2 gap-10 lg:gap-12 items-start">
          <div>
            <h2 className="text-2xl sm:text-3xl font-bold text-stone-900 tracking-tight mb-4">What you keep.</h2>
            <ul className="space-y-3 text-sm text-stone-600">
              {DELIVERABLES.map((d) => (
                <li key={d} className="flex items-start gap-2">
                  <span className="text-emerald-600 font-bold mt-0.5 shrink-0">✓</span>
                  <span>{d}</span>
                </li>
              ))}
            </ul>
            <p className="mt-6 text-sm text-stone-500 leading-relaxed">
              The recommendation is input to your review. Whether the agent goes to production is your
              team&apos;s decision.
            </p>
          </div>
          <div className="border border-stone-200 rounded-2xl p-6 sm:p-8 bg-stone-50">
            <h3 className="text-lg font-bold text-stone-900 mb-2">Supported execution paths</h3>
            <p className="text-sm text-stone-500 leading-relaxed mb-5">
              The pilot configures Guard on one path the agent already uses.
            </p>
            <ul className="space-y-3 text-sm">
              {EXECUTION_PATHS.map((p) => (
                <li key={p.label} className="flex items-start gap-3">
                  <span className="text-stone-400 font-mono shrink-0 w-20">{p.label}</span>
                  <span className="text-stone-600">{p.detail}</span>
                </li>
              ))}
            </ul>
            <p className="mt-5 text-xs text-stone-400 leading-relaxed">
              If your agent runs somewhere else, tell us when you get in touch and we&apos;ll say
              upfront whether it fits.{" "}
              <Link href="/docs" className="underline hover:text-stone-700 transition-colors">
                Integration docs →
              </Link>
            </p>
          </div>
        </section>

        {/* CTA */}
        <section className="mb-16 sm:mb-20 px-6 py-16 sm:py-20 bg-stone-950 text-center">
          <h2 className="text-2xl sm:text-3xl font-bold text-white tracking-tight mb-4 max-w-2xl mx-auto">
            Tell us about the agent.
          </h2>
          <p className="text-stone-400 text-sm sm:text-base leading-relaxed max-w-xl mx-auto mb-8">
            Describe what the agent does, what it can access or change, and what is holding up approval.
            We&apos;ll reply with a proposed pilot scope.
          </p>
          <a
            href={PILOT_MAILTO}
            className="inline-flex rounded-xl bg-white text-stone-900 px-8 py-4 text-base font-semibold hover:bg-stone-100 transition-colors min-h-[48px] items-center justify-center"
          >
            Scope a Security Pilot
          </a>
          <p className="mt-6 text-sm text-stone-400">Or email hello@conductai.ai</p>
        </section>

      </main>
    </div>
  )
}
