import type { Metadata } from "next"
import Link from "next/link"
import { ArrowDown, ArrowRight, FileSearch, LockKeyhole, Terminal } from "lucide-react"

import {
  LOCAL_SCAN_CHECKS,
  LOCAL_SCAN_CLIENTS,
  LOCAL_SCAN_FINDING_EXAMPLE,
  LOCAL_SCAN_LIMITATIONS,
  LOCAL_SCAN_LINKS,
  LOCAL_SCAN_QUICKSTART,
} from "@/components/marketing/discovery/localScanContent"
import { CopyableCommands } from "@/components/marketing/discovery/CopyableCommands"

export const metadata: Metadata = {
  title: "Free Local AI Agent Security Scan — ConductAI Discover",
  description:
    "Run conduct scan locally to inspect supported AI agent and MCP configuration. Get actionable security findings without an account or report upload.",
  alternates: { canonical: LOCAL_SCAN_LINKS.landing },
}

export default function DiscoveryPage() {
  return (
    <div className="bg-white text-stone-900">
      <section className="mx-auto max-w-6xl px-6 pb-16 pt-16 sm:pt-24" aria-labelledby="discovery-heading">
        <div className="grid items-center gap-12 lg:grid-cols-2">
          <div>
            <p className="mb-5 inline-flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" aria-hidden="true" />
              Conduct Discover · Local scan available
            </p>
            <h1 id="discovery-heading" className="text-4xl font-black leading-[1.08] tracking-tight sm:text-5xl">
              Understand your AI setup.
              <span className="block text-stone-500">Keep the scan local.</span>
            </h1>
            <p className="mt-6 max-w-xl text-lg leading-relaxed text-stone-600">
              Inspect supported AI coding-agent and MCP configuration, review security findings,
              and decide what to protect. No account required.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <a href="#run-local-scan" className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-stone-900 px-6 py-3 text-sm font-semibold text-white transition-colors hover:bg-stone-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-stone-900">
                Run your first scan <ArrowDown size={16} aria-hidden="true" />
              </a>
              <a href={LOCAL_SCAN_LINKS.source} className="inline-flex min-h-[44px] items-center gap-2 rounded-xl border border-stone-200 px-6 py-3 text-sm font-semibold transition-colors hover:bg-stone-50">
                Read the scan reference <ArrowRight size={16} aria-hidden="true" />
              </a>
            </div>
            <p className="mt-5 text-sm text-stone-500">Free local scanning. No trial countdown.</p>
          </div>

          <div className="overflow-hidden rounded-2xl border border-stone-800 bg-stone-950 shadow-xl" id="run-local-scan">
            <div className="flex items-center gap-2 border-b border-stone-800 px-5 py-4 text-xs text-stone-400">
              <Terminal size={16} aria-hidden="true" />
              <h2 className="font-medium text-stone-200">Run in your terminal</h2>
            </div>
            <div className="space-y-6 p-5 sm:p-6">
              <CopyableCommands commands={LOCAL_SCAN_QUICKSTART} label="Install and scan commands" />
              <div className="border-t border-stone-800 pt-5 text-sm leading-relaxed text-stone-400">
                Use Python 3.9 or later in your preferred environment. Installing or updating the package
                uses the network. The scan itself runs offline.
              </div>
              <Link href={LOCAL_SCAN_LINKS.cli} className="inline-flex min-h-[44px] items-center gap-2 text-sm font-semibold text-stone-200 hover:text-white">
                CLI installation help <ArrowRight size={15} aria-hidden="true" />
              </Link>
            </div>
          </div>
        </div>
        <div className="mt-12 border-t border-stone-100 pt-7">
          <p className="text-xs font-semibold uppercase tracking-widest text-stone-500">Supported configuration adapters</p>
          <ul className="mt-4 flex flex-wrap gap-x-6 gap-y-3 text-sm font-semibold text-stone-600" aria-label="Supported configuration adapters">
            {LOCAL_SCAN_CLIENTS.map(client => <li key={client}>{client}</li>)}
          </ul>
          <p className="mt-3 text-sm text-stone-500">Detected configuration does not establish a running agent or active protection.</p>
        </div>
      </section>

      <section className="border-y border-stone-100 bg-stone-50" aria-labelledby="findings-heading">
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="mb-3 text-xs font-semibold uppercase tracking-widest text-stone-500">From discovery to a useful next step</p>
          <h2 id="findings-heading" className="text-3xl font-bold tracking-tight">Findings with a reason and a fix.</h2>
          <p className="mt-4 max-w-2xl leading-relaxed text-stone-600">The initial checks flag specific configuration risks. Each finding names the rule, severity, selected source and a recommended manual action.</p>
          <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {LOCAL_SCAN_CHECKS.map(check => (
              <article key={check.id} className="rounded-xl border border-stone-200 bg-white p-5">
                <p className="font-mono text-xs font-semibold text-stone-600">{check.id}</p>
                <h3 className="mt-3 font-bold">{check.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-stone-600">{check.description}</p>
              </article>
            ))}
          </div>
          <div className="mt-6 rounded-xl border border-stone-200 bg-white p-5 sm:p-6">
            <p className="mb-3 text-xs font-semibold uppercase tracking-widest text-stone-500">Illustrative report excerpt</p>
            <pre tabIndex={0} aria-label="Example security finding" className="overflow-x-auto whitespace-pre-wrap break-words font-mono text-sm leading-7 text-stone-700"><code>{LOCAL_SCAN_FINDING_EXAMPLE}</code></pre>
            <p className="mt-3 text-sm text-stone-500">Your findings and coverage depend on the supported files in your selected scope.</p>
          </div>
        </div>
      </section>

      <section className="mx-auto grid max-w-6xl gap-12 px-6 py-16 lg:grid-cols-2" aria-labelledby="coverage-heading">
        <div>
          <FileSearch className="mb-4 text-stone-400" size={24} aria-hidden="true" />
          <h2 id="coverage-heading" className="text-2xl font-bold tracking-tight">Know what was assessed.</h2>
          <p className="mt-4 leading-relaxed text-stone-600">Every report includes coverage and limitations. Unreadable or malformed selected files produce partial or failed results, even when there are no findings.</p>
          <ul className="mt-5 list-disc space-y-3 pl-5 text-sm leading-relaxed text-stone-600">
            {LOCAL_SCAN_LIMITATIONS.map(limitation => <li key={limitation}>{limitation}</li>)}
          </ul>
        </div>
        <div className="rounded-2xl border border-stone-200 bg-stone-50 p-7">
          <LockKeyhole className="mb-4 text-stone-400" size={24} aria-hidden="true" />
          <h2 className="text-2xl font-bold tracking-tight">Your report stays with you.</h2>
          <p className="mt-4 leading-relaxed text-stone-600">Scanning creates no account, device fingerprint or persistent installation ID. It uploads no report or telemetry and changes no configuration. This page explains the command; you run it on your own machine.</p>
          <h3 className="mt-7 font-bold">Choose protection when you are ready.</h3>
          <p className="mt-3 text-sm leading-relaxed text-stone-600">A separate sign-in and workspace review can lead to policy preview and explicit tool setup. These steps use the network and setup can change configuration. Signing in alone does not upload or attach your anonymous scan.</p>
          <a href={`${LOCAL_SCAN_LINKS.source}#connecting-a-user-later`} className="mt-5 inline-flex min-h-[44px] items-center gap-2 text-sm font-semibold hover:underline">
            Review the optional protection steps <ArrowRight size={16} aria-hidden="true" />
          </a>
        </div>
      </section>
    </div>
  )
}
