// Test helper: does an href resolve to a real App Router page? Route groups
// "(x)" are transparent; "[param]" segments match any value.
import { existsSync, readdirSync } from "node:fs"
import path from "node:path"

const APP_DIR = path.join(process.cwd(), "src", "app")

function hasPage(dir: string): boolean {
  return ["page.tsx", "page.ts", "page.jsx"].some(f => existsSync(path.join(dir, f)))
}

function match(dir: string, segs: string[]): boolean {
  if (segs.length === 0) {
    if (hasPage(dir)) return true
  }
  const entries = readdirSync(dir, { withFileTypes: true }).filter(e => e.isDirectory())
  for (const e of entries) {
    if (/^\(.+\)$/.test(e.name) && match(path.join(dir, e.name), segs)) return true
  }
  if (segs.length === 0) return false
  const [head, ...rest] = segs
  for (const e of entries) {
    if (e.name === head || /^\[[^\]]+\]$/.test(e.name)) {
      if (match(path.join(dir, e.name), rest)) return true
    }
  }
  return false
}

export function routeExists(href: string): boolean {
  const pathname = href.split(/[?#]/)[0]
  return match(APP_DIR, pathname.split("/").filter(Boolean))
}
