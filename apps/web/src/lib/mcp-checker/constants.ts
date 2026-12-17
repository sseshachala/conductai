/**
 * Vocabulary, limits and rule text for the browser-local MCP configuration checker.
 *
 * Mirrors the Conduct CLI local scan (conduct-cli 0.21.2, ruleset 2026-12-11.1,
 * packages/conduct-cli/src/conduct_cli/local_scan/). Rule ids MCP-001 to MCP-006
 * correspond to the CLI rules of the same id. WEB-001 has no CLI equivalent.
 */

export const MIRRORED_CLI_VERSION = "0.21.2"
export const MIRRORED_RULESET_VERSION = "2026-12-11.1"

/** Input limits. The text never leaves the browser; limits protect the tab. */
export const MAX_INPUT_BYTES = 256 * 1024
export const MAX_SERVERS = 100
export const MAX_NAME_LENGTH = 64
export const MAX_ARGS_PER_SERVER = 200

export type Severity = "high" | "medium" | "low"
export const SEVERITY_ORDER: Record<Severity, number> = { high: 3, medium: 2, low: 1 }

export type RuleId =
  | "MCP-001"
  | "MCP-002"
  | "MCP-003"
  | "MCP-004"
  | "MCP-005"
  | "MCP-006"
  | "WEB-001"

export interface RuleDetail {
  severity: Severity
  title: string
  why: string
  fix: string
  limitation: string
}

export const RULE_DETAILS: Record<RuleId, RuleDetail> = {
  "MCP-001": {
    severity: "high",
    title: "Credential stored directly in MCP configuration",
    why: "A literal token in a config file is easily copied into chats, commits, backups and screenshots, and anyone who reads the file can use it.",
    fix: "Move the credential to an environment reference such as ${TOKEN} or a credential store. Rotate it if this configuration has been shared or committed.",
    limitation:
      "Detects secret-like field and flag names with literal values, and credentials in URLs. It does not recognise secrets by their shape alone.",
  },
  "MCP-002": {
    severity: "high",
    title: "Remote MCP endpoint uses unencrypted HTTP",
    why: "Plain http:// sends tool calls, results and any credentials in the clear, so anyone on the network path can read or alter them.",
    fix: "Use an HTTPS endpoint. Plain http:// is only appropriate for loopback addresses such as localhost.",
    limitation: "The endpoint is never contacted, so this does not verify that HTTPS is available.",
  },
  "MCP-003": {
    severity: "low",
    title: "Remote MCP endpoint has no declared authentication",
    why: "Without a declared token or header, the server may accept any caller, or may rely on a sign-in the client negotiates that this check cannot see.",
    fix: "Configure a header or token from an environment reference or credential store, or confirm that your client completes OAuth sign-in for this server.",
    limitation:
      "Applies to url-configured remote endpoints; loopback endpoints are excluded. Client-negotiated OAuth and server-side access control are not visible in configuration.",
  },
  "MCP-004": {
    severity: "medium",
    title: "MCP package launcher runs an unpinned package version",
    why: "An unpinned package (or one resolved as latest, often with npx -y) is fetched and run automatically, so a compromised or changed release runs on your machine without review.",
    fix: "Pin an exact reviewed version, for example name@1.2.3 or name==1.2.3, and avoid @latest.",
    limitation: "Applies to npx, bunx, uvx and pipx launchers. Container image tags, lockfiles and package integrity are not assessed.",
  },
  "MCP-005": {
    severity: "medium",
    title: "MCP server is launched through inline shell or interpreter code",
    why: "A shell string or eval option hides what actually runs, is easy to tamper with, and can chain extra commands with the server's full local authority.",
    fix: "Launch a reviewed executable or script file directly with explicit arguments, instead of a shell command string, eval option or encoded command.",
    limitation:
      "Recognises POSIX shells and cmd with command text that chains, pipes, redirects or substitutes; PowerShell -Command and -EncodedCommand; and interpreter eval options. Plain wrappers such as cmd /c npx are not flagged. The inline code is not shown or executed.",
  },
  "MCP-006": {
    severity: "high",
    title: "MCP server configuration disables TLS certificate verification",
    why: "With certificate checks off, an attacker on the network can impersonate the server and read or change everything the agent sends.",
    fix: "Remove the verification override and trust the required certificate authority through a supported CA bundle setting instead.",
    limitation:
      "Recognises NODE_TLS_REJECT_UNAUTHORIZED=0, PYTHONHTTPSVERIFY=0 and common explicit insecure TLS flags. Settings inherited from the shell are not visible.",
  },
  "WEB-001": {
    severity: "medium",
    title: "Filesystem MCP server is given a very broad root (web checker advisory)",
    why: "A filesystem server rooted at /, a home directory or a drive root lets an agent read and, depending on the server, change almost any file you own.",
    fix: "Point the filesystem server at the specific project directory it needs, and prefer read-only access where the server supports it.",
    limitation:
      "Web-only advisory with no CLI rule id. Matches the reference filesystem server package with a root, home or drive-root path argument; other servers are not assessed.",
  },
}

/** Keys whose value is a map of servers, in the order they are looked for. */
export const SERVER_MAP_PATHS: readonly (readonly string[])[] = [
  ["mcpServers"],
  ["servers"],
  ["mcp", "servers"],
  ["context_servers"],
  ["mcp_servers"],
]

export const EXECUTABLE_SUFFIXES = [".exe", ".cmd", ".bat", ".com"]
export const WINDOWS_LAUNCHER_SUFFIXES = [".exe", ".cmd", ".bat", ".ps1"]
export const POSIX_SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "ash"])
export const WINDOWS_COMMAND_SHELL = "cmd"
export const WINDOWS_COMMAND_OPTIONS = new Set(["/c", "/k", "/r"])
export const SHELL_CONTROL_MARKERS = [";", "|", "&", "<", ">", "`", "$(", "\n", "^"]
export const POWERSHELLS = new Set(["powershell", "pwsh"])
export const POWERSHELL_COMMAND = "command"
export const POWERSHELL_ENCODED = new Set(["e", "ec", "en", "enc", "encodedcommand"])
export const POWERSHELL_ENCODED_PREFIX = "encodedc"
export const INTERPRETER_EVAL_OPTIONS: Record<string, ReadonlySet<string>> = {
  python: new Set(["-c"]),
  node: new Set(["-e", "--eval", "-p", "--print"]),
  bun: new Set(["-e", "--eval", "-p", "--print"]),
  ruby: new Set(["-e"]),
  perl: new Set(["-e", "-E"]),
  php: new Set(["-r"]),
  osascript: new Set(["-e"]),
}
export const INTERPRETER_EVAL_SUBCOMMANDS: Record<string, ReadonlySet<string>> = {
  deno: new Set(["eval"]),
  bun: new Set(["eval"]),
}
export const PYTHON_EXECUTABLE = /^(?:python[0-9]*(?:\.[0-9]+)*|py)$/

export const TLS_DISABLE_ENV: Record<string, ReadonlySet<string>> = {
  NODE_TLS_REJECT_UNAUTHORIZED: new Set(["0"]),
  PYTHONHTTPSVERIFY: new Set(["0"]),
}
export const TLS_DISABLE_ARGUMENTS = new Set([
  "--insecure",
  "--allow-insecure",
  "--no-verify-ssl",
  "--no-ssl-verify",
  "--ignore-certificate-errors",
  "--tls-skip-verify",
  "--insecure-skip-tls-verify",
  "--skip-tls-verify",
  "--no-check-certificate",
])

export const SECRET_FIELD_PARTS = ["token", "secret", "password", "passwd", "credential"]
export const SECRET_FIELD_NAMES = ["authorization", "apikey", "privatekey", "accesskey", "clientsecret"]
export const SECRET_REFERENCE_FIELDS = new Set(["bearer_token_env_var", "env_http_headers"])
export const PLACEHOLDER_PATTERN =
  /^(?:\$\{(?:env:)?[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z_][A-Za-z0-9_]*%)$/
export const CREDENTIAL_MAPPING_FIELDS = ["env", "headers", "http_headers", "httpHeaders"]
export const URL_FIELDS = ["url", "serverUrl"]
export const ENV_REFERENCE_FIELDS = ["bearer_token_env_var", "env_vars"]
export const HEADER_REFERENCE_FIELDS = ["env_http_headers"]
export const CREDENTIAL_COMMAND_ARGUMENTS = new Set(["--header-command"])
export const CREDENTIAL_COMMAND_FIELDS = ["headersHelper"]
export const LOCAL_HOSTS = new Set(["localhost", "localhost."])

export const PACKAGE_LAUNCHERS = new Set(["npx", "bunx", "uvx", "pipx"])
export const KNOWN_LAUNCHERS = new Set([
  "npx", "npm", "pnpm", "yarn", "bunx", "bun", "deno", "node", "uvx", "uv", "pipx",
  "python", "python3", "py", "docker", "podman", "java", "go", "dotnet", "cargo",
])
export const PINNED_PACKAGE = /^@?[^@=\s]+(?:@|==)v?[0-9][A-Za-z0-9.+-]*$/
export const PACKAGE_SUBCOMMANDS = new Set(["run"])
export const PACKAGE_OPTIONS = new Set(["-p", "--package", "--from"])
export const AUTO_CONFIRM_FLAGS = new Set(["-y", "--yes"])

export const FILESYSTEM_SERVER_MARKER = "server-filesystem"
export const BROAD_ROOTS = new Set(["/", "~", "$HOME", "${HOME}", "%USERPROFILE%", "/Users", "/home"])
export const BROAD_ROOT_PATTERNS = [/^[A-Za-z]:[\\/]?$/, /^~[\\/]?$/, /^\/(?:Users|home)[\\/]?$/, /^\/(?:Users|home)\/[^/]+[\\/]?$/]

/** Values shaped like credentials are never echoed, even in package positions. */
export const CREDENTIAL_SHAPES = [
  /^(?:cond_|sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|glpat-|eyJ)/i,
  /^(?=[A-Za-z0-9+/=-]*[0-9])(?=[A-Za-z0-9+/=-]*[A-Za-z])[A-Za-z0-9+/=-]{32,}$/,
]
export const SAFE_PACKAGE_SPEC = /^@?[A-Za-z0-9][A-Za-z0-9._~/-]*(?:(?:@|==)[A-Za-z0-9._+-]*)?$/
export const MAX_PACKAGE_DISPLAY = 80
