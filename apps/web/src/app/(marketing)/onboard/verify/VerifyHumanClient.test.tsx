import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import VerifyHumanClient from "./VerifyHumanClient"
import { TURNSTILE_SCRIPT_ID } from "./verify-constants"
import { metadata } from "./page"

vi.mock("@/lib/auth/runtime", () => ({ apiUrl: () => "https://api.test" }))

type Opts = { callback: (t: string) => void; "error-callback": () => void }
let opts: Opts | undefined

function stubTurnstile() {
  window.turnstile = {
    render: vi.fn((_el: HTMLElement, o: Record<string, unknown>) => { opts = o as unknown as Opts; return "w1" }),
    reset: vi.fn(),
    remove: vi.fn(),
  }
}

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockResolvedValue({ status, json: async () => body })
  vi.stubGlobal("fetch", fn)
  return fn
}

async function solve(token = "tok") {
  await waitFor(() => expect(opts).toBeDefined())
  await act(async () => { opts!.callback(token) })
}

beforeEach(() => { opts = undefined })
afterEach(() => {
  delete window.turnstile
  document.getElementById(TURNSTILE_SCRIPT_ID)?.remove()
  vi.unstubAllGlobals()
})

describe("/onboard/verify", () => {
  it("is not indexed and sends no referrer (ct is in the URL)", () => {
    expect(metadata.robots).toEqual({ index: false, follow: false })
    expect(metadata.referrer).toBe("no-referrer")
  })

  it("explains a missing ct and loads no Turnstile script", () => {
    render(<VerifyHumanClient ct="" siteKey="site" />)
    expect(screen.getByRole("heading", { name: "This link is incomplete" })).toBeInTheDocument()
    expect(document.getElementById(TURNSTILE_SCRIPT_ID)).toBeNull()
  })

  it("explains that verification is unavailable when the site key is unset", () => {
    render(<VerifyHumanClient ct="abc" siteKey="" />)
    expect(screen.getByRole("heading", { name: "Trial verification is unavailable" })).toBeInTheDocument()
    expect(document.getElementById(TURNSTILE_SCRIPT_ID)).toBeNull()
  })

  it("injects the Turnstile script when the API is not loaded yet", () => {
    render(<VerifyHumanClient ct="abc" siteKey="site" />)
    const script = document.getElementById(TURNSTILE_SCRIPT_ID) as HTMLScriptElement
    expect(script.src).toContain("challenges.cloudflare.com/turnstile/v0/api.js")
  })

  it("posts ct + token and shows the copyable link on success", async () => {
    stubTurnstile()
    const fetchFn = mockFetch(200, { status: "verified" })
    render(<VerifyHumanClient ct="abc" siteKey="site" />)
    await solve("tok-1")
    expect(fetchFn).toHaveBeenCalledWith("https://api.test/guard/trial/verify-human", expect.objectContaining({
      method: "POST", body: JSON.stringify({ ct: "abc", turnstile_token: "tok-1" }),
    }))
    expect(await screen.findByText("Verified. Return to your terminal and paste this page's link.")).toBeInTheDocument()
    expect(screen.getByLabelText("This page's link")).toHaveValue(window.location.href)
    expect(screen.getByRole("button", { name: "Copy link" })).toBeInTheDocument()
  })

  it("shows a retryable failure when the check is rejected", async () => {
    stubTurnstile()
    mockFetch(400, { detail: "human_verification_failed" })
    render(<VerifyHumanClient ct="abc" siteKey="site" />)
    await solve()
    expect(await screen.findByRole("heading", { name: "The check didn't pass" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(screen.getByRole("heading", { name: "Confirm you're human" })).toBeInTheDocument()
  })

  it("shows a widget error as a failure", async () => {
    stubTurnstile()
    render(<VerifyHumanClient ct="abc" siteKey="site" />)
    await waitFor(() => expect(opts).toBeDefined())
    act(() => { opts!["error-callback"]() })
    expect(screen.getByRole("heading", { name: "The check didn't pass" })).toBeInTheDocument()
  })

  it.each([
    [410, "challenge_invalid_or_expired", "This link has expired"],
    [503, "trial_signups_paused", "Trial signups are paused"],
    [503, "human_verification_unavailable", "Trial verification is unavailable"],
    [429, "rate_limited", "Too many attempts"],
  ])("maps HTTP %s %s to its state", async (status, detail, heading) => {
    stubTurnstile()
    mockFetch(status, { detail })
    render(<VerifyHumanClient ct="abc" siteKey="site" />)
    await solve()
    expect(await screen.findByRole("heading", { name: heading })).toBeInTheDocument()
  })

  it("treats a network failure as an error", async () => {
    stubTurnstile()
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")))
    render(<VerifyHumanClient ct="abc" siteKey="site" />)
    await solve()
    expect(await screen.findByRole("heading", { name: "Something went wrong" })).toBeInTheDocument()
  })
})
