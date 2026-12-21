"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { apiUrl } from "@/lib/auth/runtime"
import {
  TURNSTILE_ACTION, TURNSTILE_SCRIPT_ID, TURNSTILE_SCRIPT_SRC, VERIFY_HUMAN_PATH,
  stateForResponse, type VerifyState,
} from "./verify-constants"

type TurnstileApi = {
  render: (el: HTMLElement, opts: Record<string, unknown>) => string
  reset: (id?: string) => void
  remove: (id?: string) => void
}

declare global {
  interface Window { turnstile?: TurnstileApi }
}

function loadTurnstile(onReady: () => void): () => void {
  if (window.turnstile) { onReady(); return () => {} }
  let script = document.getElementById(TURNSTILE_SCRIPT_ID) as HTMLScriptElement | null
  if (!script) {
    script = document.createElement("script")
    script.id = TURNSTILE_SCRIPT_ID
    script.src = TURNSTILE_SCRIPT_SRC
    script.async = true
    script.defer = true
    document.head.appendChild(script)
  }
  script.addEventListener("load", onReady)
  const s = script
  return () => s.removeEventListener("load", onReady)
}

const COPY: Record<Exclude<VerifyState, "challenge" | "submitting" | "verified">, { title: string; body: string }> = {
  missing_ct: {
    title: "This link is incomplete",
    body: "Open the full link from your verification email. If it was cut off, re-run the installer to get a new one.",
  },
  no_site_key: {
    title: "Trial verification is unavailable",
    body: "The human check is not configured on this site right now, so CLI trial signups can't be completed. Please try again later or sign up at conductai.ai.",
  },
  failed: {
    title: "The check didn't pass",
    body: "Please try the check again. If it keeps failing, disable browser extensions that block scripts and retry.",
  },
  expired: {
    title: "This link has expired",
    body: "The link is invalid, expired or already used. Re-run the installer in your terminal to get a new one.",
  },
  unavailable: {
    title: "Trial verification is unavailable",
    body: "We couldn't complete the human check right now. Please try again in a few minutes.",
  },
  paused: {
    title: "Trial signups are paused",
    body: "New CLI trials are temporarily paused. Please try again later.",
  },
  rate_limited: {
    title: "Too many attempts",
    body: "Please wait a while before trying again.",
  },
  error: {
    title: "Something went wrong",
    body: "We couldn't reach the verification service. Check your connection and try again.",
  },
}

export default function VerifyHumanClient({ ct, siteKey }: { ct: string; siteKey: string }) {
  const initial: VerifyState = !ct ? "missing_ct" : !siteKey ? "no_site_key" : "challenge"
  const [state, setState] = useState<VerifyState>(initial)
  const [pageUrl, setPageUrl] = useState("")
  const [copied, setCopied] = useState(false)
  const widgetEl = useRef<HTMLDivElement>(null)
  const widgetId = useRef<string | undefined>(undefined)

  const submit = useCallback(async (token: string) => {
    setState("submitting")
    try {
      const res = await fetch(`${apiUrl()}${VERIFY_HUMAN_PATH}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ct, turnstile_token: token }),
      })
      let detail = ""
      try { detail = String((await res.json())?.detail ?? "") } catch { /* non-JSON body */ }
      setState(stateForResponse(res.status, detail))
    } catch {
      setState("error")
    }
  }, [ct])

  useEffect(() => {
    if (state !== "challenge") return
    return loadTurnstile(() => {
      if (!window.turnstile || !widgetEl.current || widgetId.current) return
      widgetId.current = window.turnstile.render(widgetEl.current, {
        sitekey: siteKey,
        action: TURNSTILE_ACTION,
        callback: (token: string) => { void submit(token) },
        "error-callback": () => setState("failed"),
        "expired-callback": () => window.turnstile?.reset(widgetId.current),
      })
    })
  }, [state, siteKey, submit])

  useEffect(() => {
    if (state === "verified") setPageUrl(window.location.href)
    if (state !== "challenge" && state !== "submitting" && widgetId.current) {
      window.turnstile?.remove(widgetId.current)
      widgetId.current = undefined
    }
  }, [state])

  const copy = async () => {
    try { await navigator.clipboard.writeText(pageUrl); setCopied(true) } catch { setCopied(false) }
  }

  return (
    <div className="max-w-xl mx-auto px-6 py-24 text-center">
      {state === "verified" ? (
        <>
          <div className="mx-auto mb-6 h-14 w-14 rounded-full bg-emerald-50 flex items-center justify-center">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" className="text-emerald-600" aria-hidden="true">
              <path d="M20 6L9 17l-5-5" />
            </svg>
          </div>
          <h1 className="text-3xl font-semibold text-stone-900 mb-3">Verified</h1>
          <p className="text-stone-500 leading-relaxed mb-8">
            Verified. Return to your terminal and paste this page&apos;s link.
          </p>
          <div className="flex gap-2">
            <input
              readOnly aria-label="This page's link" value={pageUrl}
              onFocus={(e) => e.currentTarget.select()}
              className="flex-1 min-w-0 rounded-lg border border-stone-200 bg-stone-50 px-3 py-2 font-mono text-sm text-stone-700"
            />
            <button type="button" onClick={copy}
              className="rounded-lg bg-stone-900 px-4 py-2 text-sm font-medium text-white hover:bg-stone-700 transition-colors">
              {copied ? "Copied" : "Copy link"}
            </button>
          </div>
        </>
      ) : state === "challenge" || state === "submitting" ? (
        <>
          <h1 className="text-3xl font-semibold text-stone-900 mb-3">Confirm you&apos;re human</h1>
          <p className="text-stone-500 leading-relaxed mb-8">
            One quick check to finish your Conduct CLI trial signup.
          </p>
          <div ref={widgetEl} data-testid="turnstile-widget" className="flex justify-center min-h-[65px]" />
          {state === "submitting" && <p role="status" className="mt-4 text-sm text-stone-500">Verifying…</p>}
        </>
      ) : (
        <>
          <h1 className="text-3xl font-semibold text-stone-900 mb-3">{COPY[state].title}</h1>
          <p className="text-stone-500 leading-relaxed mb-8">{COPY[state].body}</p>
          {(state === "failed" || state === "error") && (
            <button type="button" onClick={() => setState("challenge")}
              className="rounded-lg bg-stone-900 px-4 py-2 text-sm font-medium text-white hover:bg-stone-700 transition-colors">
              Try again
            </button>
          )}
        </>
      )}
    </div>
  )
}
