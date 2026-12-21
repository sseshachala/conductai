import type { MetadataRoute } from "next"

type ChangeFrequency = NonNullable<MetadataRoute.Sitemap[number]["changeFrequency"]>

export interface PublicRoute {
  path: string
  priority: number
  changeFrequency: ChangeFrequency
}

const route = (path: string, priority: number, changeFrequency: ChangeFrequency = "monthly"): PublicRoute => ({
  path,
  priority,
  changeFrequency,
})

const BLOG_SLUGS = [
  "autonomous-agents-need-an-autonomous-guard",
  "cedar-cant-say-warn",
  "conduct-guard-discover",
  "conduct-is-open-today",
  "fix-this-code",
  "governing-37-ai-agents-in-production",
  "guard-and-security-loop",
  "guard-lands-in-litellm-mainline",
  "guard-on-agentic-governance-benchmark",
  "launch-hero",
  "mcp-enterprise-ready-what-the-spec-doesnt-solve",
  "mcp-gateway-launch",
  "one-policy-every-llm-call",
  "one-policy-five-agent-frameworks",
  "openrouter-one-policy-every-model",
  "rtk-how-we-cut-93-percent-of-cli-tokens",
  "stop-paying-opus-prices-for-haiku-work",
  "threat-modeling-is-a-playbook",
  "vendor-is-watching-are-you",
  "which-ai-model-for-which-task",
  "why-ai-reads-your-whole-file-when-it-only-needs-three-functions",
  "your-siem-sees-every-agent-decision",
]

/**
 * Every indexable public marketing URL. A route-manifest test compares this list
 * with the pages on disk, so a new public page must be added here or to
 * NON_INDEXED_ROUTES. Redirect sources must never appear here.
 */
export const PUBLIC_ROUTES: PublicRoute[] = [
  route("/", 1.0, "weekly"),
  route("/guard", 0.9, "weekly"),
  route("/products/guard", 0.9, "weekly"),
  route("/products/discover", 0.9, "weekly"),
  route("/discovery", 0.9, "weekly"),
  route("/mcp-gateway", 0.8),
  route("/evidence", 0.8),
  route("/pricing", 0.8),
  route("/security", 0.7),
  route("/solutions", 0.8),
  route("/solutions/ai-agent-security", 0.8),
  route("/solutions/engineering-leaders", 0.8),
  route("/solutions/security-compliance", 0.8),
  route("/solutions/action-governance", 0.7),
  route("/solutions/memory-hardening", 0.7),
  route("/solutions/okta-plus-conduct", 0.7),
  route("/solutions/financial-services", 0.7),
  route("/solutions/life-sciences", 0.7),
  route("/solutions/nemo-guardrails", 0.7),
  route("/registry", 0.8, "weekly"),
  route("/use-cases", 0.8),
  route("/compare", 0.7),
  route("/open-source", 0.7),
  route("/sdd", 0.7),
  route("/deployment", 0.6),
  route("/frameworks", 0.6),
  route("/router", 0.6),
  route("/team-os", 0.5),
  route("/team-os/license", 0.3),
  route("/what-is-conduct-ai", 0.6),
  route("/benchmark", 0.6),
  route("/eval", 0.6),
  route("/partners", 0.5),
  route("/about", 0.5),
  route("/book-demo", 0.5),
  route("/docs", 0.7, "weekly"),
  route("/docs/discovery", 0.6),
  route("/docs/lens", 0.6),
  route("/docs/mcp-setup", 0.6),
  route("/docs/schema", 0.5),
  route("/tools", 0.6),
  route("/tools/conduct-cli", 0.6),
  route("/tools/agent-booster", 0.6),
  route("/tools/mcp-scanner", 0.6),
  route("/token-guardrails", 0.5),
  route("/blog", 0.8, "weekly"),
  ...BLOG_SLUGS.map((slug) => route(`/blog/${slug}`, 0.6)),
  route("/privacy", 0.3),
  route("/terms", 0.3),
]

/** Static marketing pages deliberately left out of the sitemap, with the reason. */
export const NON_INDEXED_ROUTES: Record<string, string> = {
  "/cli-login-success": "Transient CLI sign-in landing page",
  "/onboard/verify": "One-time CLI trial verification link (carries a challenge token)",
}

/**
 * Pages owned by other in-flight work. They may exist on disk without being listed
 * here yet; their owners add them to PUBLIC_ROUTES when they ship.
 */
export const PENDING_OWNER_ROUTES: readonly string[] = []
