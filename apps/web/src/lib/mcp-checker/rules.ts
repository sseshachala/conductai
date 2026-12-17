/**
 * Passive checks mirroring conduct-cli local_scan (rules.py, mcp_inventory.py,
 * mcp_config_rules.py). Entries are only inspected as data: nothing is executed,
 * fetched or evaluated, and secret values are never copied into evidence.
 */
import {
  AUTO_CONFIRM_FLAGS,
  CREDENTIAL_COMMAND_ARGUMENTS,
  CREDENTIAL_COMMAND_FIELDS,
  CREDENTIAL_MAPPING_FIELDS,
  CREDENTIAL_SHAPES,
  ENV_REFERENCE_FIELDS,
  EXECUTABLE_SUFFIXES,
  FILESYSTEM_SERVER_MARKER,
  BROAD_ROOTS,
  BROAD_ROOT_PATTERNS,
  HEADER_REFERENCE_FIELDS,
  INTERPRETER_EVAL_OPTIONS,
  INTERPRETER_EVAL_SUBCOMMANDS,
  KNOWN_LAUNCHERS,
  LOCAL_HOSTS,
  MAX_PACKAGE_DISPLAY,
  PACKAGE_LAUNCHERS,
  PACKAGE_OPTIONS,
  PACKAGE_SUBCOMMANDS,
  PINNED_PACKAGE,
  PLACEHOLDER_PATTERN,
  POSIX_SHELLS,
  POWERSHELLS,
  POWERSHELL_COMMAND,
  POWERSHELL_ENCODED,
  POWERSHELL_ENCODED_PREFIX,
  PYTHON_EXECUTABLE,
  SAFE_PACKAGE_SPEC,
  SECRET_FIELD_NAMES,
  SECRET_FIELD_PARTS,
  SECRET_REFERENCE_FIELDS,
  SHELL_CONTROL_MARKERS,
  TLS_DISABLE_ARGUMENTS,
  TLS_DISABLE_ENV,
  URL_FIELDS,
  WINDOWS_COMMAND_OPTIONS,
  WINDOWS_COMMAND_SHELL,
  WINDOWS_LAUNCHER_SUFFIXES,
  type RuleId,
} from "./constants"
import { isRecord, maskSecret, safeLabel } from "./text"

export interface RuleHit {
  rule: RuleId
  evidence: string[]
}

type Entry = Record<string, unknown>

/** Own-property lookup, so names such as "constructor" never reach Object.prototype. */
function own<T>(map: Record<string, T>, key: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined
}

/** Thrown for entries the checker cannot read; reported as a coverage issue. */
export class InvalidEntryError extends Error {}

export function secretField(key: string): boolean {
  const normalised = key.toLowerCase().replace(/[^a-z0-9]/g, "")
  return (
    SECRET_FIELD_NAMES.some((name) => normalised.endsWith(name)) ||
    SECRET_FIELD_PARTS.some((part) => normalised.includes(part))
  )
}

export function literalValue(value: unknown): value is string {
  if (typeof value !== "string" || value.trim() === "") return false
  const candidate = value.trim().replace(/^Bearer\s+/i, "")
  return !PLACEHOLDER_PATTERN.test(candidate)
}

function isReference(value: unknown): boolean {
  return typeof value === "string" && value.trim() !== "" && !literalValue(value)
}

function baseName(command: string): string {
  return command.replace(/\//g, "\\").split("\\").pop() ?? ""
}

function stripSuffix(name: string, suffixes: string[]): string {
  const hit = suffixes.find((suffix) => name.endsWith(suffix))
  return hit ? name.slice(0, -hit.length) : name
}

export function executableName(command: string): string {
  const name = stripSuffix(baseName(command).toLowerCase(), EXECUTABLE_SUFFIXES)
  return PYTHON_EXECUTABLE.test(name) ? "python" : name
}

export function launcherName(command: string): string | null {
  let name = stripSuffix(baseName(command).toLowerCase(), WINDOWS_LAUNCHER_SUFFIXES)
  if (/^python[0-9]+(?:\.[0-9]+)*$/.test(name)) name = name.startsWith("python3") ? "python3" : "python"
  return KNOWN_LAUNCHERS.has(name) ? name : null
}

function stringArgs(entry: Entry): string[] {
  const args = entry.args
  if (args === undefined) return []
  if (!Array.isArray(args)) throw new InvalidEntryError("args must be a list")
  if (args.some((value) => typeof value !== "string")) throw new InvalidEntryError("args must be strings")
  return args as string[]
}

function credentialShaped(value: string): boolean {
  return CREDENTIAL_SHAPES.some((shape) => shape.test(value))
}

/* ---- MCP-001 / MCP-002 -------------------------------------------------- */

function parseEndpoint(raw: unknown): URL {
  if (typeof raw !== "string") throw new InvalidEntryError("endpoint must be a string")
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    throw new InvalidEntryError("endpoint is not a valid URL")
  }
  if ((url.protocol !== "http:" && url.protocol !== "https:") || !url.hostname) {
    throw new InvalidEntryError("endpoint scheme is not supported")
  }
  return url
}

export function isLoopbackHost(hostname: string): boolean {
  const host = hostname.replace(/^\[|\]$/g, "").toLowerCase()
  return /^127(?:\.\d{1,3}){3}$/.test(host) || host === "::1" || LOCAL_HOSTS.has(host)
}

function credentialArgumentIndexes(args: string[]): number[] {
  const hits: number[] = []
  args.forEach((value, index) => {
    if (value.startsWith("--")) {
      const sep = value.indexOf("=")
      const key = sep === -1 ? value : value.slice(0, sep)
      if (secretField(key)) {
        const content = sep === -1 ? args[index + 1] : value.slice(sep + 1)
        if (literalValue(content)) hits.push(index)
      }
    }
    const colon = value.indexOf(":")
    if (colon !== -1 && secretField(value.slice(0, colon)) && literalValue(value.slice(colon + 1))) {
      if (!hits.includes(index)) hits.push(index)
    }
  })
  return hits
}

function credentialEvidence(entry: Entry, args: string[], endpoints: Map<string, URL>): string[] {
  const evidence: string[] = []
  for (const field of CREDENTIAL_MAPPING_FIELDS) {
    const values = entry[field]
    if (values === undefined) continue
    if (!isRecord(values)) throw new InvalidEntryError(`${field} must be an object`)
    for (const [key, value] of Object.entries(values)) {
      if (secretField(key) && literalValue(value)) {
        evidence.push(`${field}.${safeLabel(key)}: literal value, ${maskSecret(value)}`)
      }
    }
  }
  for (const [key, value] of Object.entries(entry)) {
    if (!SECRET_REFERENCE_FIELDS.has(key) && secretField(key) && literalValue(value)) {
      evidence.push(`${safeLabel(key)}: literal value, ${maskSecret(value)}`)
    }
  }
  for (const index of credentialArgumentIndexes(args)) {
    const label = safeLabel(args[index].split(/[=:]/, 1)[0])
    evidence.push(`args[${index}] (${label}): literal value, ${maskSecret(args[index])}`)
  }
  for (const [where, url] of endpoints) {
    if (url.username || url.password) {
      evidence.push(`${where}: credentials embedded in the URL, ${maskSecret(url.username + url.password)}`)
    }
    for (const [key, value] of url.searchParams) {
      if (secretField(key) && literalValue(value)) {
        evidence.push(`${where}: query parameter "${safeLabel(key)}", ${maskSecret(value)}`)
      }
    }
  }
  return evidence
}

/** Endpoints from url/serverUrl fields and http(s) arguments, keyed by location. */
function collectEndpoints(entry: Entry, args: string[]): Map<string, URL> {
  const endpoints = new Map<string, URL>()
  for (const field of URL_FIELDS) {
    if (field in entry) endpoints.set(field, parseEndpoint(entry[field]))
  }
  args.forEach((value, index) => {
    if (/^https?:\/\//.test(value)) endpoints.set(`args[${index}]`, parseEndpoint(value))
  })
  return endpoints
}

function describeHost(url: URL): string {
  return `${url.protocol}//${safeLabel(url.host)}`
}

/* ---- MCP-003 authentication evidence ------------------------------------ */

function hasDeclaredAuth(entry: Entry, args: string[], inlineCredential: boolean): boolean {
  if (inlineCredential) return true
  for (const field of ["env", "headers", "http_headers", "httpHeaders"]) {
    const values = entry[field]
    if (isRecord(values) && Object.entries(values).some(([k, v]) => secretField(k) && isReference(v))) return true
  }
  const variable = entry[ENV_REFERENCE_FIELDS[0]]
  if (typeof variable === "string" && variable.trim()) return true
  const forwarded = entry[ENV_REFERENCE_FIELDS[1]]
  if (Array.isArray(forwarded) && forwarded.some((n) => typeof n === "string" && secretField(n))) return true
  if (HEADER_REFERENCE_FIELDS.some((f) => isRecord(entry[f]) && Object.keys(entry[f] as Entry).length > 0)) return true
  for (let index = 0; index < args.length; index += 1) {
    const value = args[index]
    const eq = value.indexOf("=")
    const key = eq === -1 ? value : value.slice(0, eq)
    if (value.startsWith("--") && secretField(key)) {
      if (isReference(eq === -1 ? args[index + 1] : value.slice(eq + 1))) return true
    }
    const colon = value.indexOf(":")
    if (colon !== -1 && secretField(value.slice(0, colon)) && isReference(value.slice(colon + 1))) return true
  }
  return (
    args.some((value) => CREDENTIAL_COMMAND_ARGUMENTS.has(value)) ||
    CREDENTIAL_COMMAND_FIELDS.some((name) => name in entry)
  )
}

/* ---- MCP-004 ------------------------------------------------------------ */

function findPackageArgument(launcher: string | null, args: string[]): number | null {
  if (!launcher || !PACKAGE_LAUNCHERS.has(launcher)) return null
  let expectValue = false
  for (let index = 0; index < args.length; index += 1) {
    const value = args[index]
    if (expectValue) return index
    const eq = value.indexOf("=")
    const option = eq === -1 ? value : value.slice(0, eq)
    if (PACKAGE_OPTIONS.has(option)) {
      if (eq !== -1) return index
      expectValue = true
      continue
    }
    if (value.startsWith("-") || (launcher === "pipx" && PACKAGE_SUBCOMMANDS.has(value))) continue
    return index
  }
  return null
}

function packageEvidence(entry: Entry, args: string[]): string[] | null {
  const command = typeof entry.command === "string" ? entry.command : ""
  const launcher = command ? launcherName(command) : null
  const index = findPackageArgument(launcher, args)
  if (index === null) return null
  let spec = args[index]
  const eq = spec.indexOf("=")
  if (PACKAGE_OPTIONS.has(spec.split("=", 1)[0]) && eq !== -1) spec = spec.slice(eq + 1)
  if (PINNED_PACKAGE.test(spec)) return null
  const shown =
    spec.length <= MAX_PACKAGE_DISPLAY && SAFE_PACKAGE_SPEC.test(spec) && !credentialShaped(spec)
      ? spec
      : "[withheld]"
  const lines = [`${launcher}: package "${shown}" is not pinned to an exact version`]
  if (args.some((value) => AUTO_CONFIRM_FLAGS.has(value))) {
    lines.push("The -y / --yes flag installs and runs it without a confirmation prompt")
  }
  return lines
}

/* ---- MCP-005 ------------------------------------------------------------ */

function commandLine(entry: Entry, args: string[]): [string, string[]] {
  const command = entry.command
  if (typeof command !== "string" || command.trim() === "") return ["", args]
  const name = executableName(command)
  const words = command.trim().split(/\s+/)
  if (words.length > 1 && !POSIX_SHELLS.has(name) && !POWERSHELLS.has(name)) {
    const first = executableName(words[0])
    if (
      POSIX_SHELLS.has(first) ||
      POWERSHELLS.has(first) ||
      first === WINDOWS_COMMAND_SHELL ||
      own(INTERPRETER_EVAL_OPTIONS, first) !== undefined ||
      own(INTERPRETER_EVAL_SUBCOMMANDS, first) !== undefined
    ) {
      return [first, [...words.slice(1), ...args]]
    }
  }
  return [name, args]
}

function powershellInline(option: string): string | null {
  if (!(option.startsWith("-") || option.startsWith("/")) || option.length < 2) return null
  const flag = option.slice(1).toLowerCase()
  if (POWERSHELL_ENCODED.has(flag) || flag.startsWith(POWERSHELL_ENCODED_PREFIX)) return "encoded command"
  if (POWERSHELL_COMMAND.startsWith(flag)) return "shell command"
  return null
}

function shellText(rest: string[]): boolean {
  const text = rest.join(" ")
  return SHELL_CONTROL_MARKERS.some((marker) => text.includes(marker))
}

export function inlineCode(entry: Entry, argList: string[]): { name: string; kind: string } | null {
  const [name, args] = commandLine(entry, argList)
  for (let position = 0; position < args.length; position += 1) {
    const value = args[position]
    const rest = args.slice(position + 1)
    const option = value.split("=", 1)[0]
    if (POSIX_SHELLS.has(name)) {
      if (value.startsWith("-") && !value.startsWith("--") && value.slice(1).includes("c")) {
        return shellText(rest) ? { name, kind: "shell command" } : null
      }
    } else if (name === WINDOWS_COMMAND_SHELL) {
      if (WINDOWS_COMMAND_OPTIONS.has(value.toLowerCase())) {
        return shellText(rest) ? { name, kind: "shell command" } : null
      }
      continue
    } else if (POWERSHELLS.has(name)) {
      const kind = powershellInline(value)
      const lower = value.toLowerCase()
      if (kind !== null || lower.startsWith("-f") || lower.startsWith("/f")) {
        return kind ? { name, kind } : null
      }
      continue
    } else if (own(INTERPRETER_EVAL_OPTIONS, name)?.has(option)) {
      return { name, kind: "interpreter eval option" }
    } else if (own(INTERPRETER_EVAL_SUBCOMMANDS, name)?.has(value)) {
      return { name, kind: "interpreter eval subcommand" }
    }
    if (!value.startsWith("-")) return null
  }
  return null
}

/* ---- MCP-006 ------------------------------------------------------------ */

function tlsEvidence(entry: Entry, args: string[]): string[] {
  const lines: string[] = []
  const env = entry.env
  if (isRecord(env)) {
    for (const [key, value] of Object.entries(env)) {
      const disabling = own(TLS_DISABLE_ENV, key.toUpperCase())
      if (disabling && literalValue(String(value)) && disabling.has(String(value).trim())) {
        lines.push(`env.${safeLabel(key)} is set to ${String(value).trim()}`)
      }
    }
  }
  args.forEach((value, index) => {
    if (TLS_DISABLE_ARGUMENTS.has(value.split("=", 1)[0].toLowerCase())) {
      lines.push(`args[${index}]: ${safeLabel(value.split("=", 1)[0])}`)
    }
  })
  return lines
}

/* ---- WEB-001 ------------------------------------------------------------ */

function broadRoot(path: string): boolean {
  return BROAD_ROOTS.has(path) || BROAD_ROOT_PATTERNS.some((pattern) => pattern.test(path))
}

function filesystemEvidence(args: string[]): string[] {
  if (!args.some((value) => value.includes(FILESYSTEM_SERVER_MARKER))) return []
  const lines: string[] = []
  args.forEach((value, index) => {
    if (!value.startsWith("-") && !value.includes(FILESYSTEM_SERVER_MARKER) && broadRoot(value.trim())) {
      lines.push(`args[${index}]: allowed root "${safeLabel(value.trim())}"`)
    }
  })
  return lines
}

/** Run every check against one server entry. Throws InvalidEntryError when unreadable. */
export function checkEntry(entry: unknown): RuleHit[] {
  if (!isRecord(entry)) throw new InvalidEntryError("server entry must be an object")
  const args = stringArgs(entry)
  const endpoints = collectEndpoints(entry, args)
  if (endpoints.size === 0 && typeof entry.command !== "string") {
    throw new InvalidEntryError("missing command or url")
  }
  const hits: RuleHit[] = []
  const credentials = credentialEvidence(entry, args, endpoints)
  if (credentials.length) hits.push({ rule: "MCP-001", evidence: credentials })

  const insecure = [...endpoints]
    .filter(([, url]) => url.protocol === "http:" && !isLoopbackHost(url.hostname))
    .map(([where, url]) => `${where}: ${describeHost(url)} is plain http to a non-loopback host`)
  if (insecure.length) hits.push({ rule: "MCP-002", evidence: insecure })

  const remote = URL_FIELDS.map((field) => [field, endpoints.get(field)] as const).find(
    ([, url]) => url && !isLoopbackHost(url.hostname),
  )
  if (remote && remote[1] && !hasDeclaredAuth(entry, args, credentials.length > 0)) {
    hits.push({
      rule: "MCP-003",
      evidence: [`${remote[0]}: ${describeHost(remote[1])} declares no auth header, token or credential command`],
    })
  }
  const pinned = packageEvidence(entry, args)
  if (pinned) hits.push({ rule: "MCP-004", evidence: pinned })

  const inline = inlineCode(entry, args)
  if (inline) {
    hits.push({ rule: "MCP-005", evidence: [`${inline.name}: ${inline.kind} detected (text not shown)`] })
  }
  const tls = tlsEvidence(entry, args)
  if (tls.length) hits.push({ rule: "MCP-006", evidence: tls })

  const filesystem = filesystemEvidence(args)
  if (filesystem.length) hits.push({ rule: "WEB-001", evidence: filesystem })
  return hits
}
