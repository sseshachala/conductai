import {
  MAX_SERVERS,
  MIRRORED_CLI_VERSION,
  MIRRORED_RULESET_VERSION,
  RULE_DETAILS,
  SEVERITY_ORDER,
  type RuleId,
  type Severity,
} from "./constants"
import { parseConfig } from "./parse"
import { InvalidEntryError, checkEntry } from "./rules"
import { isRecord, safeLabel } from "./text"

export interface Finding {
  ruleId: RuleId
  severity: Severity
  title: string
  server: string
  evidence: string[]
  why: string
  fix: string
  limitation: string
}

export interface CoverageIssue {
  server: string
  message: string
}

export type CheckResult =
  | {
      ok: true
      findings: Finding[]
      serversChecked: number
      serversSkipped: number
      issues: CoverageIssue[]
      mapPath: string
      cliVersion: string
      rulesetVersion: string
    }
  | { ok: false; error: string }

/** Check pasted MCP client configuration text. Pure and synchronous: no I/O of any kind. */
export function checkConfig(text: string): CheckResult {
  const parsed = parseConfig(text)
  if (!parsed.ok) return { ok: false, error: parsed.error }
  const findings: Finding[] = []
  const issues: CoverageIssue[] = []
  let checked = 0
  let skipped = 0
  const entries = parsed.servers.slice(0, MAX_SERVERS)
  if (parsed.servers.length > MAX_SERVERS) {
    issues.push({
      server: "(configuration)",
      message: `Only the first ${MAX_SERVERS} servers were checked; ${parsed.servers.length - MAX_SERVERS} were not assessed.`,
    })
  }
  for (const [name, entry] of entries) {
    const label = safeLabel(name)
    if (isRecord(entry) && (entry.disabled === true || entry.enabled === false)) {
      skipped += 1
      continue
    }
    try {
      const hits = checkEntry(entry)
      checked += 1
      for (const hit of hits) {
        const detail = RULE_DETAILS[hit.rule]
        findings.push({
          ruleId: hit.rule,
          severity: detail.severity,
          title: detail.title,
          server: label,
          evidence: hit.evidence,
          why: detail.why,
          fix: detail.fix,
          limitation: detail.limitation,
        })
      }
    } catch (error) {
      if (!(error instanceof InvalidEntryError)) throw error
      issues.push({ server: label, message: `Not assessed: ${error.message}.` })
    }
  }
  findings.sort(
    (a, b) => SEVERITY_ORDER[b.severity] - SEVERITY_ORDER[a.severity] || a.ruleId.localeCompare(b.ruleId),
  )
  return {
    ok: true,
    findings,
    serversChecked: checked,
    serversSkipped: skipped,
    issues,
    mapPath: parsed.mapPath,
    cliVersion: MIRRORED_CLI_VERSION,
    rulesetVersion: MIRRORED_RULESET_VERSION,
  }
}

export { MAX_INPUT_BYTES, MAX_SERVERS } from "./constants"
