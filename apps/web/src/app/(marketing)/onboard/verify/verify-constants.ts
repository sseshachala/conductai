// Cloudflare Turnstile human check for the anonymous CLI trial.
// Script is injected only by VerifyHumanClient, i.e. only on /onboard/verify.
export const TURNSTILE_SCRIPT_ID = "cf-turnstile-script"
export const TURNSTILE_SCRIPT_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
export const TURNSTILE_ACTION = "trial_verify"
export const VERIFY_HUMAN_PATH = "/guard/trial/verify-human"

export type VerifyState =
  | "missing_ct"
  | "no_site_key"
  | "challenge"
  | "submitting"
  | "verified"
  | "failed"
  | "expired"
  | "unavailable"
  | "paused"
  | "rate_limited"
  | "error"

/** Map an API response from /guard/trial/verify-human to a page state. */
export function stateForResponse(status: number, detail: string): VerifyState {
  if (status >= 200 && status < 300) return "verified"
  if (status === 400) return "failed"
  if (status === 410) return "expired"
  if (status === 429) return "rate_limited"
  if (status === 503 && detail === "trial_signups_paused") return "paused"
  if (status === 503) return "unavailable"
  return "error"
}
