import { readdirSync, readFileSync, statSync } from "node:fs"
import { createRequire } from "node:module"
import path from "node:path"
import { describe, expect, it } from "vitest"

import robots from "@/app/robots"
import sitemap from "@/app/sitemap"
import { DISCOVER_PRODUCT, GUARD_PRODUCT } from "@/components/marketing/products/productContent"
import { pageMetadata } from "./metadata"
import { NON_INDEXED_ROUTES, PENDING_OWNER_ROUTES, PUBLIC_ROUTES } from "./routes"
import { SITE_URL, absoluteUrl } from "./site"
import { breadcrumbJsonLd, softwareApplicationJsonLd } from "./structuredData"

const WEB_ROOT = path.resolve(__dirname, "../../..")
const APP_DIR = path.join(WEB_ROOT, "src/app")
const MARKETING_DIR = path.join(APP_DIR, "(marketing)")
const nextConfig = createRequire(import.meta.url)(path.join(WEB_ROOT, "next.config.js")) as {
  redirects: () => Promise<Array<{ source: string; destination: string }>>
}

function pageFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name)
    if (statSync(full).isDirectory()) return pageFiles(full)
    return name === "page.tsx" ? [full] : []
  })
}

function routeOf(file: string): string {
  const rel = path.relative(MARKETING_DIR, path.dirname(file)).split(path.sep).join("/")
  return rel === "" ? "/" : `/${rel}`
}

const staticPages = pageFiles(MARKETING_DIR)
  .map((file) => ({ file, route: routeOf(file) }))
  .filter(({ route }) => !route.includes("["))

describe("sitemap route manifest", () => {
  const listed = new Set(PUBLIC_ROUTES.map((r) => r.path))

  it("lists every static marketing page or explains the omission", () => {
    const missing = staticPages
      .map(({ route }) => route)
      .filter((route) => !listed.has(route) && !(route in NON_INDEXED_ROUTES) && !PENDING_OWNER_ROUTES.includes(route))
    expect(missing).toEqual([])
  })

  it("lists only pages that exist", () => {
    const onDisk = new Set(staticPages.map(({ route }) => route))
    expect([...listed].filter((route) => !onDisk.has(route))).toEqual([])
  })

  it("has no duplicates", () => {
    expect(listed.size).toBe(PUBLIC_ROUTES.length)
  })

  it("never lists a redirect source", async () => {
    const sources = (await nextConfig.redirects()).map((r) => r.source)
    expect(PUBLIC_ROUTES.filter((r) => sources.includes(r.path))).toEqual([])
  })

  it("includes the product pages and not unreleased tools", () => {
    const urls = sitemap().map((entry) => entry.url)
    expect(urls).toContain(`${SITE_URL}/products/guard`)
    expect(urls).toContain(`${SITE_URL}/products/discover`)
    expect(urls).toContain(SITE_URL)
    expect(urls.some((url) => url.includes("mcp-scanner"))).toBe(false)
    expect(urls.every((url) => url.startsWith(`${SITE_URL}`) && !url.endsWith("/") || url === SITE_URL)).toBe(true)
  })

  it("is not blocked by robots and advertises the sitemap", () => {
    const rules = robots().rules
    const disallow = (Array.isArray(rules) ? rules[0] : rules).disallow as string[]
    const blocked = PUBLIC_ROUTES.filter((r) => disallow.some((prefix) => r.path.startsWith(prefix)))
    expect(blocked).toEqual([])
    expect(robots().sitemap).toBe(`${SITE_URL}/sitemap.xml`)
  })
})

describe("canonical URLs", () => {
  it("root layout canonical is relative so every page is self-referencing", () => {
    const layout = readFileSync(path.join(APP_DIR, "layout.tsx"), "utf8")
    expect(layout).toMatch(/canonical:\s*"\.\/"/)
    expect(layout).not.toMatch(/canonical:\s*"https:/)
  })

  it("explicit page canonicals point at the page's own route", () => {
    const wrong = staticPages.flatMap(({ file, route }) => {
      const match = readFileSync(file, "utf8").match(/canonical:\s*"([^"]+)"/)
      return match && (match[1].startsWith("http") ? match[1] : absoluteUrl(match[1])) !== absoluteUrl(route) ? [`${route} -> ${match[1]}`] : []
    })
    expect(wrong).toEqual([])
  })

  it("product pages set a canonical through the shared helper", () => {
    for (const product of [GUARD_PRODUCT, DISCOVER_PRODUCT]) {
      const source = readFileSync(path.join(MARKETING_DIR, product.path, "page.tsx"), "utf8")
      expect(source).toContain("pageMetadata(")
      expect(source).toContain(`path: ${product === GUARD_PRODUCT ? "GUARD_PRODUCT" : "DISCOVER_PRODUCT"}.path`)
      const meta = pageMetadata({ title: "t", description: "d", path: product.path })
      expect(meta.alternates?.canonical).toBe(absoluteUrl(product.path))
      expect(meta.openGraph).toMatchObject({ url: absoluteUrl(product.path) })
    }
  })
})

describe("structured data", () => {
  it("builds SoftwareApplication and breadcrumb nodes from page facts", () => {
    const node = softwareApplicationJsonLd({ name: "X", description: "d", path: "/products/x", featureList: ["a"], free: true })
    expect(node["@type"]).toBe("SoftwareApplication")
    expect(node.url).toBe(`${SITE_URL}/products/x`)
    expect(node).toHaveProperty("offers.price", "0")
    expect(softwareApplicationJsonLd({ name: "X", description: "d", path: "/x", featureList: [] })).not.toHaveProperty("offers")
    expect(breadcrumbJsonLd([{ name: "Home", path: "/" }]).itemListElement[0].item).toBe(SITE_URL)
  })
})

describe("internal links", () => {
  const onDisk = new Set(pageFiles(APP_DIR).map((file) => {
    const rel = path.relative(APP_DIR, path.dirname(file)).split(path.sep)
      .filter((seg) => !/^\(.*\)$/.test(seg)).join("/")
    return rel === "" ? "/" : `/${rel}`
  }))

  async function unresolved(hrefs: string[]): Promise<string[]> {
    const sources = (await nextConfig.redirects()).map((r) => r.source)
    return hrefs.filter((href) => {
      const clean = href.split("#")[0].split("?")[0]
      return !onDisk.has(clean) && !sources.includes(clean) && !["/sign-in", "/sign-up", "/install"].includes(clean)
    })
  }

  const hrefsIn = (text: string) => [...text.matchAll(/(?:href[=:]\s*"|\[\s*"[^"]+",\s*")(\/[^"]*)"/g)].map((m) => m[1])

  it("product page content links only to routes that exist", async () => {
    const hrefs = [GUARD_PRODUCT, DISCOVER_PRODUCT].flatMap((p) => [p.primaryCta.href, p.secondaryCta.href, ...p.related.map((l) => l.href)])
    expect(await unresolved(hrefs)).toEqual([])
  })

  it("marketing nav and footer links resolve", async () => {
    const hrefs = hrefsIn(readFileSync(path.join(MARKETING_DIR, "layout.tsx"), "utf8"))
    expect(hrefs.length).toBeGreaterThan(20)
    expect(await unresolved(hrefs)).toEqual([])
  })
})

describe("redirects", () => {
  it("keeps existing URLs working", async () => {
    const redirects = await nextConfig.redirects()
    const byTarget = Object.fromEntries(redirects.map((r) => [r.source, r.destination]))
    expect(byTarget["/products/agent-booster"]).toBe("/tools/agent-booster")
    expect(byTarget["/guard-landing"]).toBe("/guard")
    expect(byTarget["/playbooks"]).toBe("/registry")
    expect(byTarget["/products"]).toBe("/guard")
  })
})
