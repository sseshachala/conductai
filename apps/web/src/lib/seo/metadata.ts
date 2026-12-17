import type { Metadata } from "next"
import { SITE_NAME, absoluteUrl } from "./site"

interface PageMetadataInput {
  title: string
  description: string
  /** Site-relative path, for example `/products/guard`. Used for canonical and og:url. */
  path: string
}

/** Page metadata with a self-referencing canonical, og:url and consistent social tags. */
export function pageMetadata({ title, description, path }: PageMetadataInput): Metadata {
  const url = absoluteUrl(path)
  return {
    title,
    description,
    alternates: { canonical: url },
    openGraph: { title, description, url, siteName: SITE_NAME, type: "website" },
    twitter: { card: "summary_large_image", title, description },
  }
}
