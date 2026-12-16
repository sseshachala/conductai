import { ProductPage } from "@/components/marketing/products/ProductPage"
import { DISCOVER_FEATURES, DISCOVER_PRODUCT } from "@/components/marketing/products/productContent"
import { pageMetadata } from "@/lib/seo/metadata"

const DESCRIPTION =
  "Run conduct scan locally to inspect supported AI coding-agent and MCP configuration. Free, account-free, and nothing is uploaded."

export const metadata = pageMetadata({
  title: "Conduct Discover: free local AI agent security scan",
  description: DESCRIPTION,
  path: DISCOVER_PRODUCT.path,
})

export default function DiscoverProductPage() {
  return (
    <ProductPage content={DISCOVER_PRODUCT} productName="Conduct Discover" description={DESCRIPTION} features={DISCOVER_FEATURES} free />
  )
}
