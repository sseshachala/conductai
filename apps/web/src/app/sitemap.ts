import type { MetadataRoute } from "next"
import { PUBLIC_ROUTES } from "@/lib/seo/routes"
import { absoluteUrl } from "@/lib/seo/site"

// No lastModified: a build-time "now" would claim every page changed on every deploy.
export default function sitemap(): MetadataRoute.Sitemap {
  return PUBLIC_ROUTES.map(({ path, priority, changeFrequency }) => ({
    url: absoluteUrl(path),
    changeFrequency,
    priority,
  }))
}
