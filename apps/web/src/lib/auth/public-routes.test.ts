import { describe, expect, it } from "vitest"

import { PUBLIC_ROUTES } from "@/lib/seo/routes"
import { isPublicPath } from "./public-routes"

describe("public routes", () => {
  it("every page in the sitemap is served without sign-in", () => {
    const gated = PUBLIC_ROUTES.map((r) => r.path).filter((path) => !isPublicPath(path))
    expect(gated).toEqual([])
  })

  it("product pages are public and the console is not", () => {
    expect(isPublicPath("/products/guard")).toBe(true)
    expect(isPublicPath("/products/discover")).toBe(true)
    expect(isPublicPath("/tools/mcp-scanner")).toBe(true)
    expect(isPublicPath("/theguard/policies")).toBe(false)
    expect(isPublicPath("/install.sh")).toBe(true)
    expect(isPublicPath("/installxsh")).toBe(false)
    expect(isPublicPath("/onboard/verify")).toBe(true)
    expect(isPublicPath("/onboard/other")).toBe(false)
  })
})
