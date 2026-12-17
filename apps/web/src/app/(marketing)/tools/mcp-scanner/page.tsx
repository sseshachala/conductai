import { pageMetadata } from "@/lib/seo/metadata"
import { McpChecker } from "./_components/McpChecker"
import { ChecksSection, IntroSection, NextStepsSection, PrivacySection } from "./_components/InfoSections"

export const metadata = pageMetadata({
  title: "Free MCP security checker. ConductAI",
  description:
    "Paste an MCP client configuration and get sanitised findings in your browser: inline credentials, plain HTTP, unpinned packages, inline shell launchers and more. Nothing is uploaded.",
  path: "/tools/mcp-scanner",
})

export default function McpScannerPage() {
  return (
    <>
      <IntroSection />
      <PrivacySection />
      <McpChecker />
      <ChecksSection />
      <NextStepsSection />
    </>
  )
}
