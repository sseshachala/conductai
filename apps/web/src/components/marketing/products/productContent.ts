import {
  LOCAL_SCAN_CHECKS,
  LOCAL_SCAN_CLIENTS,
  LOCAL_SCAN_COMMANDS,
  LOCAL_SCAN_LIMITATIONS,
} from "@/components/marketing/discovery/localScanContent"

export type AvailabilityStatus = "Available" | "Advisory" | "Preview"

export interface ProductSurface {
  name: string
  status: AvailabilityStatus
  detail: string
}

export interface ProductLink {
  href: string
  label: string
}

export interface ProductPageContent {
  path: string
  breadcrumbName: string
  eyebrow: string
  title: string
  lede: string
  availability: string
  primaryCta: ProductLink
  secondaryCta: ProductLink
  surfacesHeading: string
  surfacesIntro: string
  surfaces: readonly ProductSurface[]
  stepsHeading: string
  steps: readonly { title: string; body: string }[]
  command?: string
  limitationsHeading: string
  limitations: readonly string[]
  related: readonly ProductLink[]
}

export const GUARD_PRODUCT: ProductPageContent = {
  path: "/products/guard",
  breadcrumbName: "Guard",
  eyebrow: "Conduct Guard",
  title: "Runtime policy for AI agent actions.",
  lede:
    "Guard checks agent tool calls and model requests against your workspace policy, " +
    "returns allow, warn, block or approval-required, and records every decision in a hash-chained audit trail.",
  availability: "Available now. Sign-in required. Coverage differs by surface, as listed below.",
  primaryCta: { href: "/sign-up", label: "Create a workspace" },
  secondaryCta: { href: "/book-demo", label: "Book a demo" },
  surfacesHeading: "Where Guard enforces today",
  surfacesIntro:
    "Each surface has its own enforcement point. The status shows whether Guard stops the action or only advises the agent.",
  surfaces: [
    {
      name: "CLI hooks",
      status: "Available",
      detail:
        "Pre-tool-use hooks for Claude Code, Codex, Copilot CLI, Cursor and Windsurf check each tool call against the synced policy before it runs. A block stops the call.",
    },
    {
      name: "LLM gateway",
      status: "Available",
      detail:
        "A proxy for Anthropic Messages, OpenAI Chat Completions and OpenAI Responses requests. Prompts and replies are checked, and an approval-required result withholds the call until it is approved.",
    },
    {
      name: "MCP guard_check",
      status: "Advisory",
      detail:
        "The Conduct MCP server exposes guard_check. The agent calls it and is instructed to obey the verdict. It records each check, but it cannot stop a tool the agent chooses to run anyway.",
    },
  ],
  stepsHeading: "How a decision is made",
  steps: [
    { title: "Check", body: "The hook, gateway or MCP call sends the action to Guard before it runs." },
    { title: "Decide", body: "Guard evaluates workspace policy and returns allow, warn, block or approval required." },
    { title: "Approve", body: "Approval requests can be answered from Slack with Approve or Reject." },
    { title: "Record", body: "Each decision is written to an audit trail where every entry hashes the one before it." },
  ],
  limitationsHeading: "Limits to know about",
  limitations: [
    "Hook enforcement applies only on machines where the hook is installed and the policy has synced. Run conduct guard tool verify to check a client.",
    "Hooks check the call before it runs. Reply and streaming checks are provided by the gateway, not by hooks.",
    "Live acceptance results for each surface are still pending in the published enforcement matrix.",
    "Air-gapped installs are not generally available. See the deployment page for current status.",
  ],
  related: [
    { href: "/guard", label: "Guard overview" },
    { href: "/mcp-gateway", label: "MCP policy" },
    { href: "/evidence", label: "Audit evidence" },
    { href: "/deployment", label: "Deployment options" },
    { href: "/products/discover", label: "Conduct Discover" },
  ],
}

export const GUARD_FEATURES = [
  "Pre-tool-use hooks for Claude Code, Codex, Copilot CLI, Cursor and Windsurf",
  "LLM gateway for Anthropic Messages and OpenAI Chat Completions and Responses",
  "Allow, warn, block and approval-required decisions",
  "Slack approval buttons",
  "Hash-chained audit trail",
] as const

export const DISCOVER_PRODUCT: ProductPageContent = {
  path: "/products/discover",
  breadcrumbName: "Discover",
  eyebrow: "Conduct Discover",
  title: "See your AI agent setup. Keep the scan local.",
  lede:
    `conduct scan reads the supported configuration for ${LOCAL_SCAN_CLIENTS.join(", ")} and reports ` +
    "security findings with manual fixes. It needs no account and uploads nothing.",
  availability: "Available now. Free, local and account-free. Python 3.9 or later.",
  primaryCta: { href: "/discovery", label: "Run your first scan" },
  secondaryCta: { href: "/tools/conduct-cli", label: "About the CLI" },
  surfacesHeading: "What the scan checks today",
  surfacesIntro: "Four rules ship in the released scanner. Findings carry severity, confidence and a manual fix.",
  surfaces: LOCAL_SCAN_CHECKS.map((check) => ({
    name: `${check.id}: ${check.title}`,
    status: "Available" as const,
    detail: check.description,
  })),
  stepsHeading: "Run it",
  steps: [
    { title: "Install", body: "Install the conduct-cli package. Installing uses the network; scanning does not." },
    { title: "Scan", body: "Run conduct scan. Add --project to include one project's configuration." },
    { title: "Review", body: "Read the findings and fix them by hand. The scan never changes your files." },
    { title: "Automate", body: "Use --format json with --fail-on-findings to gate CI on the result." },
  ],
  command: [LOCAL_SCAN_COMMANDS.install, LOCAL_SCAN_COMMANDS.scan].join("\n"),
  limitationsHeading: "What a scan cannot tell you",
  limitations: LOCAL_SCAN_LIMITATIONS,
  related: [
    { href: "/discovery", label: "Full scan walkthrough" },
    { href: "/docs/discovery", label: "Discovery docs" },
    { href: "/products/guard", label: "Conduct Guard" },
    { href: "/pricing", label: "Pricing" },
  ],
}

export const DISCOVER_FEATURES = [
  "Local scan of Claude Code, Codex, Cursor, Windsurf and Copilot CLI configuration",
  "Detects literal credentials and insecure remote transport in MCP configuration",
  "Flags unsafe Codex and Claude Code permission defaults",
  "Text, Markdown and versioned JSON output with CI exit codes",
] as const
