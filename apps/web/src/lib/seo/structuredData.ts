import { CLI_PACKAGE_URL, SITE_NAME, SITE_URL, SOURCE_REPOSITORY, absoluteUrl } from "./site"

export const organizationJsonLd = {
  "@context": "https://schema.org",
  "@type": "Organization",
  name: SITE_NAME,
  url: SITE_URL,
  logo: absoluteUrl("/icon.png"),
  sameAs: [SOURCE_REPOSITORY],
} as const

interface SoftwareInput {
  name: string
  description: string
  path: string
  /** Only include features that ship today. */
  featureList: readonly string[]
  /** Free to use with no account (true) or not stated (omit). */
  free?: boolean
}

/** SoftwareApplication node for a product page. Mirrors only claims shown on that page. */
export function softwareApplicationJsonLd({ name, description, path, featureList, free }: SoftwareInput) {
  return {
    "@context": "https://schema.org",
    "@type": "SoftwareApplication",
    name,
    description,
    url: absoluteUrl(path),
    applicationCategory: "SecurityApplication",
    operatingSystem: "Cross-platform",
    publisher: { "@type": "Organization", name: SITE_NAME, url: SITE_URL },
    sameAs: [SOURCE_REPOSITORY, CLI_PACKAGE_URL],
    featureList,
    ...(free ? { offers: { "@type": "Offer", price: "0", priceCurrency: "USD" } } : {}),
  }
}

export function breadcrumbJsonLd(items: ReadonlyArray<{ name: string; path: string }>) {
  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: items.map((item, index) => ({
      "@type": "ListItem",
      position: index + 1,
      name: item.name,
      item: absoluteUrl(item.path),
    })),
  }
}
