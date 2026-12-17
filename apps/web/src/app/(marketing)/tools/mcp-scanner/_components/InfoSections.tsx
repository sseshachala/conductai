import { GUARD_PROTECT_COMMAND, LOCAL_INSTALL_COMMAND, LOCAL_SCAN_COMMAND } from "./constants"
import { MIRRORED_CLI_VERSION } from "@/lib/mcp-checker/constants"

const CHECKS: [string, string][] = [
  ["MCP-001", "Credentials written directly into env, headers, arguments or URLs"],
  ["MCP-002", "Plain http:// endpoints to non-loopback hosts"],
  ["MCP-003", "Remote servers with no declared authentication"],
  ["MCP-004", "Unpinned packages run through npx, bunx, uvx or pipx, including npx -y"],
  ["MCP-005", "Servers launched through inline shell or interpreter code"],
  ["MCP-006", "Disabled TLS certificate verification"],
  ["WEB-001", "Filesystem server given /, a home directory or a drive root (web-only advisory)"],
]

export function IntroSection() {
  return (
    <section className="px-6 pt-16 pb-6 text-center">
      <h1 className="text-4xl sm:text-5xl font-bold text-stone-900 tracking-tight max-w-3xl mx-auto">
        Free MCP configuration security checker
      </h1>
      <p className="mt-5 text-lg text-stone-700 max-w-2xl mx-auto leading-relaxed">
        Paste an MCP client configuration and get findings with evidence and a manual fix. No signup, and the
        configuration never leaves your browser.
      </p>
    </section>
  )
}

export function PrivacySection() {
  return (
    <section aria-labelledby="privacy-heading" className="px-6 py-6">
      <div className="max-w-3xl mx-auto rounded-xl border border-emerald-300 bg-emerald-50 p-5 text-sm text-emerald-950">
        <h2 id="privacy-heading" className="text-base font-bold">
          How your configuration is processed
        </h2>
        <ul className="mt-2 list-disc pl-5 space-y-1">
          <li>The check runs entirely in this page, in your browser. Nothing you paste is uploaded.</li>
          <li>Nothing is stored or retained: the page does not write your configuration to cookies, local storage or anywhere else, and no server ever receives it. Closing or reloading the tab discards it.</li>
          <li>Secrets are masked in results; only their length is shown.</li>
          <li>No account is needed. Remote URL assessment is not offered here: it needs a separate safe workflow.</li>
        </ul>
      </div>
    </section>
  )
}

export function ChecksSection() {
  return (
    <section aria-labelledby="checks-heading" className="px-6 py-8">
      <div className="max-w-3xl mx-auto">
        <h2 id="checks-heading" className="text-xl font-bold text-stone-900">
          What it checks
        </h2>
        <p className="mt-2 text-sm text-stone-700">
          Rule ids MCP-001 to MCP-006 match the Conduct CLI local scan (conduct-cli {MIRRORED_CLI_VERSION}), so web
          and local findings correspond.
        </p>
        <ul className="mt-3 space-y-1 text-sm text-stone-800">
          {CHECKS.map(([id, text]) => (
            <li key={id}>
              <code className="font-mono text-xs">{id}</code> {text}
            </li>
          ))}
        </ul>
        <p className="mt-4 text-sm text-stone-700">
          Limits: configuration is read as data only. Servers are not started, endpoints are not contacted, and tool
          permissions, runtime flags and OAuth sign-ins are not visible. Claude Code settings and Codex TOML are not
          read here, so run the local scanner for those.
        </p>
      </div>
    </section>
  )
}

export function NextStepsSection() {
  return (
    <section aria-labelledby="next-heading" className="px-6 py-8 pb-16">
      <div className="max-w-3xl mx-auto">
        <h2 id="next-heading" className="text-xl font-bold text-stone-900">
          Next step: scan your real configuration locally
        </h2>
        <p className="mt-2 text-sm text-stone-700">
          The CLI finds your supported client configuration files, covers more clients and checks, and makes no network
          requests during the scan.
        </p>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-stone-900 p-4 text-sm text-stone-50">
          <code>{`${LOCAL_INSTALL_COMMAND}\n${LOCAL_SCAN_COMMAND}`}</code>
        </pre>
        <p className="mt-5 text-sm text-stone-700">
          Optional: Conduct Guard can enforce one policy across your agents&apos; tool calls, so fixes are not left to
          memory. For example, <code>{GUARD_PROTECT_COMMAND}</code> after signing in. See the{" "}
          <a className="font-semibold text-indigo-800 underline" href="/tools/conduct-cli">
            Conduct CLI
          </a>{" "}
          and{" "}
          <a className="font-semibold text-indigo-800 underline" href="/guard">
            Guard
          </a>{" "}
          pages.
        </p>
      </div>
    </section>
  )
}
