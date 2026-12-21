import type { Metadata } from "next"
import VerifyHumanClient from "./VerifyHumanClient"

export const metadata: Metadata = {
  title: "Verify your trial · Conduct AI",
  description: "Complete a quick human check to finish your Conduct CLI trial signup.",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
}

// The page carries a one-time challenge token in the query string; never cache it.
export const dynamic = "force-dynamic"

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> }

export default async function OnboardVerifyPage({ searchParams }: Props) {
  const params = await searchParams
  const raw = params.ct
  const ct = (Array.isArray(raw) ? raw[0] : raw)?.trim() || ""
  // Read on the server per request so the key works without a rebuild.
  const siteKey = process.env["NEXT_PUBLIC_TURNSTILE_SITE_KEY"] || ""
  return <VerifyHumanClient ct={ct} siteKey={siteKey} />
}
