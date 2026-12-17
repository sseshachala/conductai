import { ProductPage } from "@/components/marketing/products/ProductPage"
import { GUARD_FEATURES, GUARD_PRODUCT } from "@/components/marketing/products/productContent"
import { pageMetadata } from "@/lib/seo/metadata"

const DESCRIPTION =
  "Conduct Guard checks AI agent tool calls and model requests against workspace policy through CLI hooks and an LLM gateway, with approvals and a hash-chained audit trail."

export const metadata = pageMetadata({
  title: "Conduct Guard: runtime policy for AI agent actions",
  description: DESCRIPTION,
  path: GUARD_PRODUCT.path,
})

export default function GuardProductPage() {
  return <ProductPage content={GUARD_PRODUCT} productName="Conduct Guard" description={DESCRIPTION} features={GUARD_FEATURES} />
}
