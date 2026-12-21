/**
 * Paths served without sign-in, in Clerk createRouteMatcher syntax ("(.*)" = any suffix).
 * Every page in lib/seo/routes.ts PUBLIC_ROUTES must match one of these:
 * public-routes.test.ts enforces it, so the sitemap never points at a sign-in wall.
 */
export const PUBLIC_ROUTE_PATTERNS = ["/", "/sign-in(.*)", "/sign-up(.*)", "/compare", "/privacy", "/terms", "/benchmark(.*)", "/eval(.*)", "/registry", "/playbooks", "/token-guardrails", "/docs(.*)", "/accept-invite(.*)", "/sdd(.*)", "/tools(.*)", "/about(.*)", "/blog(.*)", "/share(.*)", "/solutions(.*)", "/partners(.*)", "/guard", "/evidence", "/mcp-gateway", "/security", "/deployment", "/pricing", "/open-source", "/router", "/team-os", "/team-os/license", "/frameworks(.*)", "/discovery", "/products(.*)", "/book-demo", "/use-cases", "/what-is-conduct-ai", "/api/mcp/guard/oauth/(.*)", "/.well-known/(.*)", "/sitemap.xml", "/robots.txt",
  // #2010 — `curl -fsSL conductai.ai/install | sh`: the shell installer must
  // never be redirected to sign-in (the shell would execute the HTML page).
  "/install", "/install.sh",
  // Anonymous CLI trial: emailed verify link runs the Turnstile human check.
  "/onboard/verify",
] as const

/** Same matching rule as createRouteMatcher for these literal patterns. */
export function isPublicPath(path: string): boolean {
  return PUBLIC_ROUTE_PATTERNS.some((pattern) => {
    const source = pattern.replace(/\.(?!\*)/g, "\\.")
    return new RegExp(`^${source}$`).test(path)
  })
}
