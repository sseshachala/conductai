"use client"

import { useId, useState } from "react"
import { MAX_INPUT_BYTES, checkConfig, type CheckResult } from "@/lib/mcp-checker"
import { SAMPLE_CONFIG, SEVERITY_STYLES } from "./constants"

/**
 * Browser-local checker. The pasted text lives only in component state and is passed
 * to a pure function. This component makes no network request and writes no storage.
 */
export function McpChecker() {
  const inputId = useId()
  const hintId = useId()
  const [text, setText] = useState("")
  const [result, setResult] = useState<CheckResult | null>(null)

  const run = () => setResult(checkConfig(text))
  const clear = () => {
    setText("")
    setResult(null)
  }

  return (
    <section aria-labelledby={`${inputId}-heading`} className="px-6 py-10">
      <div className="max-w-3xl mx-auto">
        <h2 id={`${inputId}-heading`} className="text-2xl font-bold text-stone-900 mb-4">
          Paste your MCP configuration
        </h2>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            run()
          }}
        >
          <label htmlFor={inputId} className="block text-sm font-semibold text-stone-800 mb-2">
            MCP client configuration (JSON)
          </label>
          <textarea
            id={inputId}
            aria-describedby={hintId}
            value={text}
            onChange={(event) => setText(event.target.value)}
            rows={14}
            spellCheck={false}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            className="w-full rounded-xl border border-stone-300 bg-white p-4 font-mono text-sm text-stone-900 focus:outline-none focus:ring-2 focus:ring-indigo-600"
            placeholder='{ "mcpServers": { ... } }'
          />
          <p id={hintId} className="mt-2 text-sm text-stone-600">
            Supports mcpServers (Claude Desktop, Claude Code, Cursor, Windsurf), servers (VS Code mcp.json) and mcp.servers
            (VS Code settings). Comments and trailing commas are accepted. Limit {MAX_INPUT_BYTES / 1024} KiB.
          </p>
          <div className="mt-4 flex flex-wrap gap-3">
            <button
              type="submit"
              className="rounded-lg bg-indigo-700 px-5 py-2.5 text-sm font-semibold text-white hover:bg-indigo-800 focus:outline-none focus:ring-2 focus:ring-indigo-600 focus:ring-offset-2"
            >
              Check configuration
            </button>
            <button
              type="button"
              onClick={() => {
                setText(SAMPLE_CONFIG)
                setResult(null)
              }}
              className="rounded-lg border border-stone-400 px-5 py-2.5 text-sm font-medium text-stone-800 hover:bg-stone-50 focus:outline-none focus:ring-2 focus:ring-indigo-600 focus:ring-offset-2"
            >
              Load example
            </button>
            <button
              type="button"
              onClick={clear}
              className="rounded-lg border border-stone-400 px-5 py-2.5 text-sm font-medium text-stone-800 hover:bg-stone-50 focus:outline-none focus:ring-2 focus:ring-indigo-600 focus:ring-offset-2"
            >
              Clear
            </button>
          </div>
        </form>

        <div aria-live="polite" aria-atomic="false" role="region" aria-label="Check results" className="mt-8">
          {result && <Results result={result} />}
        </div>
      </div>
    </section>
  )
}

function Results({ result }: { result: CheckResult }) {
  if (!result.ok) {
    return (
      <p role="alert" className="rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-900">
        {result.error}
      </p>
    )
  }
  const { findings, issues } = result
  return (
    <div className="space-y-5">
      <p className="text-base font-semibold text-stone-900">
        {findings.length === 0
          ? "No findings from these checks."
          : `${findings.length} finding${findings.length === 1 ? "" : "s"} across ${result.serversChecked} server${result.serversChecked === 1 ? "" : "s"} checked.`}
      </p>
      {findings.length === 0 && issues.length === 0 && (
        <p className="text-sm text-stone-700">
          No findings does not mean the configuration is secure. These checks read configuration only: they do not
          start servers, contact endpoints or see runtime settings.
        </p>
      )}
      <p className="text-xs text-stone-600">
        Read from <code>{result.mapPath}</code>. {result.serversSkipped > 0 && `${result.serversSkipped} disabled server(s) skipped. `}
        Mirrors conduct-cli {result.cliVersion} (ruleset {result.rulesetVersion}).
      </p>
      {issues.length > 0 && (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
          <p className="font-semibold">Not fully assessed</p>
          <ul className="mt-1 list-disc pl-5">
            {issues.map((issue, index) => (
              <li key={index}>
                <code>{issue.server}</code>: {issue.message}
              </li>
            ))}
          </ul>
        </div>
      )}
      {findings.map((finding, index) => (
        <article key={index} className="rounded-xl border border-stone-300 bg-white p-5">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded-full border px-2.5 py-0.5 text-xs font-bold uppercase ${SEVERITY_STYLES[finding.severity]}`}>
              {finding.severity}
            </span>
            <span className="font-mono text-xs text-stone-700">{finding.ruleId}</span>
            <span className="text-xs text-stone-700">
              Server: <code>{finding.server}</code>
            </span>
          </div>
          <h3 className="mt-2 text-base font-semibold text-stone-900">{finding.title}</h3>
          <dl className="mt-3 space-y-3 text-sm text-stone-800">
            <div>
              <dt className="font-semibold">Evidence (secrets masked)</dt>
              <dd>
                <ul className="mt-1 list-disc pl-5">
                  {finding.evidence.map((line, i) => (
                    <li key={i}>
                      <code className="break-all">{line}</code>
                    </li>
                  ))}
                </ul>
              </dd>
            </div>
            <div>
              <dt className="font-semibold">Why it matters</dt>
              <dd>{finding.why}</dd>
            </div>
            <div>
              <dt className="font-semibold">How to fix it</dt>
              <dd>{finding.fix}</dd>
            </div>
            <div>
              <dt className="font-semibold">Limits of this check</dt>
              <dd className="text-stone-700">{finding.limitation}</dd>
            </div>
          </dl>
        </article>
      ))}
    </div>
  )
}
