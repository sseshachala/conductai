import { MAX_NAME_LENGTH } from "./constants"

/** Mask a secret completely: only its length is kept. */
export function maskSecret(value: string): string {
  return `**** masked (${value.length} character${value.length === 1 ? "" : "s"})`
}

/** Printable, length-bounded label for user-supplied names (server names, keys). */
export function safeLabel(value: string, max: number = MAX_NAME_LENGTH): string {
  // eslint-disable-next-line no-control-regex
  const cleaned = value.replace(/[\u0000-\u001f\u007f-\u009f‪-‮⁦-⁩]/g, "?")
  return cleaned.length > max ? `${cleaned.slice(0, max)}...` : cleaned
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}
