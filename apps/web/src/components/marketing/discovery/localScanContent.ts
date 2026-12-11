/** Public guidance for the shipped, account-free CLI scan. */
export const LOCAL_SCAN_LINKS = {
  landing: "/discovery",
  cli: "/tools/conduct-cli",
  guard: "/guard",
  source: "https://github.com/sseshachala/conductai/blob/main/docs/reference/local-scan.md",
} as const

export const LOCAL_SCAN_COMMANDS = {
  install: "python -m pip install --upgrade conduct-cli",
  scan: "conduct scan",
  json: "conduct scan --format json",
  project: "conduct scan --project /path/to/project",
  ci: "conduct scan --format json --fail-on-findings",
  login: "conduct login --no-sync",
  workspace: "conduct switch",
  policyPreview: "conduct guard sync --dry-run",
} as const

export const LOCAL_SCAN_QUICKSTART = [
  LOCAL_SCAN_COMMANDS.install,
  LOCAL_SCAN_COMMANDS.scan,
].join("\n")

export const LOCAL_SCAN_FINDING_EXAMPLE = [
  "[high] MCP-001: Credential stored directly in MCP configuration",
  "  Fix: Move the credential to a supported environment reference",
  "  or credential store. Rotate it if shared or committed.",
].join("\n")

export const LOCAL_SCAN_CLIENTS = [
  "Claude Code", "Codex", "Cursor", "Windsurf", "Copilot CLI",
] as const

export const LOCAL_SCAN_CHECKS = [
  {
    id: "MCP-001",
    title: "Exposed credentials",
    description: "Literal credentials in supported MCP configuration fields.",
  },
  {
    id: "MCP-002",
    title: "Insecure transport",
    description: "Remote HTTP endpoints, with loopback endpoints excluded.",
  },
  {
    id: "AGENT-001",
    title: "Unsafe Codex defaults",
    description: "Unrestricted sandbox access combined with disabled approvals.",
  },
  {
    id: "AGENT-002",
    title: "Bypassed Claude Code permissions",
    description: "A default permission mode that bypasses permission prompts.",
  },
] as const

export const LOCAL_SCAN_OUTCOMES = [
  {
    code: "0",
    title: "Scan completed",
    description: "Review findings even when the scan completes successfully.",
  },
  {
    code: "1",
    title: "Findings require review",
    description: "Returned for findings only when --fail-on-findings is selected.",
  },
  {
    code: "2",
    title: "Incomplete coverage or invalid arguments",
    description: "Review status and issues. Partial or failed collection takes precedence over findings.",
  },
] as const

export const LOCAL_SCAN_LIMITATIONS = [
  "Only supported configuration files in the selected scope are inspected. Running processes and sessions are outside this scan.",
  "MCP commands are never executed. Endpoints, authentication, available tool capabilities and effective permissions remain unverified.",
  "Project files are included only when explicitly selected; nested project entries are not traversed.",
  "An empty findings list does not establish security. Runtime overrides and policy enforcement remain unverified.",
] as const
