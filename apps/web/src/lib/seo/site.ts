/** Canonical public origin and brand facts shared by sitemap, metadata and JSON-LD. */
export const SITE_URL = "https://conductai.ai"
export const SITE_NAME = "ConductAI"
export const SOURCE_REPOSITORY = "https://github.com/sseshachala/conductai"
export const CLI_PACKAGE_URL = "https://pypi.org/project/conduct-cli/"

export function absoluteUrl(path: string): string {
  if (path === "/" || path === "") return SITE_URL
  return `${SITE_URL}${path.startsWith("/") ? path : `/${path}`}`
}
