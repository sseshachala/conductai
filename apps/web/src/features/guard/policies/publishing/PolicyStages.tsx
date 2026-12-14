"use client"

// Draft → Review → Live strip for reviewed Guard policies (#2687).
// One glance answers: what is enforced now, what is waiting, what to do next.
import { useState } from "react"
import type { PolicyDiff, PolicyPublishState } from "@/lib/api/guard-policy-versions"

export const PUBLISH_DENIED_HINT = "Publishing needs the guard.policies.publish permission (admin or security)."

type Tone = "active" | "live" | "idle"

const TONES: Record<Tone, { border: string; bg: string; dot: string }> = {
  active: { border: "var(--warn, #b45309)", bg: "var(--warn-bg, #fffbeb)", dot: "var(--warn, #b45309)" },
  live: { border: "var(--success, #15803d)", bg: "var(--success-bg, #f0fdf4)", dot: "var(--success, #15803d)" },
  idle: { border: "var(--border)", bg: "transparent", dot: "var(--text-muted)" },
}

function Stage({ step, title, tone, children, testId }: {
  step: number; title: string; tone: Tone; children: React.ReactNode; testId: string
}) {
  const t = TONES[tone]
  return (
    <section data-testid={testId} aria-label={title}
      style={{ flex: "1 1 200px", minWidth: 0, border: `1px solid ${t.border}`, background: t.bg, borderRadius: 10, padding: "10px 12px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, fontWeight: 600, letterSpacing: 0.4,
        textTransform: "uppercase", color: "var(--text-muted)" }}>
        <span aria-hidden style={{ width: 7, height: 7, borderRadius: 4, background: t.dot }} />
        {step}. {title}
      </div>
      <div style={{ marginTop: 6, fontSize: 13 }}>{children}</div>
    </section>
  )
}

const Arrow = () => (
  <span aria-hidden style={{ alignSelf: "center", color: "var(--text-muted)", fontSize: 16 }}>→</span>
)

const muted: React.CSSProperties = { fontSize: 12, color: "var(--text-muted)", marginTop: 3 }

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`
}

function changeCount(diff: PolicyDiff | null): number | null {
  if (!diff) return null
  const c = diff.counts
  return c.added + c.removed + c.changed
}

export function DirectModeBanner({ canPublish, onEnable }: { canPublish: boolean; onEnable: () => void }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
      <div style={{ flex: "1 1 320px" }}>
        <strong style={{ fontSize: 13 }}>Live editing</strong>
        <div style={muted}>
          Changes go live as soon as you save them. Turn on review to collect changes in a draft and publish them
          together, with a diff and version history.
        </div>
        {!canPublish && <div style={muted}>{PUBLISH_DENIED_HINT}</div>}
      </div>
      <button type="button" className="btn btn-primary btn-sm" disabled={!canPublish}
        title={canPublish ? undefined : PUBLISH_DENIED_HINT} onClick={onEnable}>
        Turn on review
      </button>
    </div>
  )
}

function Confirm({ text, action, busy, onYes, onNo }: {
  text: string; action: string; busy: boolean; onYes: () => void; onNo: () => void
}) {
  return (
    <div role="group" aria-label={action} style={{ marginTop: 8, fontSize: 12.5 }}>
      <div>{text}</div>
      <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
        <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={onYes}>
          {busy ? "Working…" : action}
        </button>
        <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={onNo}>Cancel</button>
      </div>
    </div>
  )
}

export function PolicyStages({
  state, diff, canPublish, canEdit, onReview, onShowClients, onShowHistory, onDiscard, onUndo,
}: {
  state: PolicyPublishState
  diff: PolicyDiff | null
  canPublish: boolean
  canEdit: boolean
  onReview: () => void
  onShowClients: () => void
  onShowHistory: () => void
  /** Reset the draft to the live version. Resolves when done. */
  onDiscard: () => Promise<void>
  /** Roll back to the version before the live one. Resolves when done. */
  onUndo: () => Promise<void>
}) {
  const [confirming, setConfirming] = useState<"discard" | "undo" | null>(null)
  const [busy, setBusy] = useState(false)
  async function run(fn: () => Promise<void>) {
    setBusy(true)
    try { await fn() } finally { setBusy(false); setConfirming(null) }
  }
  const live = state.published
  const pending = state.draft_has_changes
  const count = changeCount(diff)
  const reviewDisabled = !canPublish || !pending
  const clients = state.clients.length
  const stale = state.stale_clients
  const canUndo = canPublish && !!live && live.version > 1

  return (
    <div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <Stage step={1} title="Draft" tone={pending ? "active" : "idle"} testId="stage-draft">
          {pending ? (
            <>
              <strong>{count ? plural(count, "change") : "Unpublished changes"}</strong>
              {diff && (
                <div style={muted}>
                  {diff.counts.added} added · {diff.counts.removed} removed · {diff.counts.changed} changed
                  {diff.packs.length > 0 && <> · {plural(diff.packs.length, "pack")}</>}
                </div>
              )}
              {canEdit && confirming !== "discard" && (
                <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0, marginTop: 4 }}
                  onClick={() => setConfirming("discard")}>
                  Discard draft
                </button>
              )}
              {confirming === "discard" && (
                <Confirm action="Discard changes" busy={busy} onNo={() => setConfirming(null)}
                  onYes={() => void run(onDiscard)}
                  text={`Throw away ${count ? plural(count, "change") : "these changes"} and go back to version ${live?.version}? Clients are not affected.`} />
              )}
            </>
          ) : (
            <>
              <strong>No changes</strong>
              <div style={muted}>Edit rules or install a pack below to start a draft.</div>
            </>
          )}
        </Stage>
        <Arrow />
        <Stage step={2} title="Review" tone={pending ? "active" : "idle"} testId="stage-review">
          <button type="button" className={pending ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm"}
            disabled={reviewDisabled}
            title={!canPublish ? PUBLISH_DENIED_HINT : !pending ? "Nothing to review yet." : undefined}
            style={reviewDisabled ? { opacity: 0.5, cursor: "not-allowed" } : undefined}
            onClick={onReview}>
            Review and publish
          </button>
          <div style={muted}>
            {!canPublish ? "Admin or security can publish." : pending ? "See the diff, add a note, publish." : "Nothing to review yet."}
          </div>
        </Stage>
        <Arrow />
        <Stage step={3} title="Live" tone="live" testId="stage-live">
          <strong>Version {live?.version}</strong>
          {live && (
            <div style={muted}>
              Published {new Date(live.published_at).toLocaleString()} by {live.published_by_email ?? live.published_by}
            </div>
          )}
          <div style={{ ...muted, display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0 }} onClick={onShowClients}>
              {clients === 0 ? "No clients yet"
                : stale > 0 ? `${stale} of ${plural(clients, "client")} out of date`
                : `${plural(clients, "client")} · all up to date`}
            </button>
            <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0 }} onClick={onShowHistory}>
              History
            </button>
            {canUndo && confirming !== "undo" && (
              <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0 }}
                onClick={() => setConfirming("undo")}>
                Undo last publish
              </button>
            )}
          </div>
          {confirming === "undo" && live && (
            <Confirm action={`Go back to version ${live.version - 1}`} busy={busy} onNo={() => setConfirming(null)}
              onYes={() => void run(onUndo)}
              text={`Publish a copy of version ${live.version - 1} as version ${live.version + 1}? Clients switch on their next sync. Version ${live.version} stays in history.`} />
          )}
        </Stage>
      </div>
      {pending && (
        <p role="note" style={{ fontSize: 12.5, margin: "8px 0 0", color: "var(--warn, #b45309)" }}>
          Clients still enforce version {live?.version}. Your draft takes effect only after it is published.
        </p>
      )}
    </div>
  )
}
