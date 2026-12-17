import Link from "next/link"
import type { MouseEvent as ReactMouseEvent } from "react"

/** Where an audit event came from. Every field is optional: older rows carry none. */
export interface EventOrigin {
  hook_session_id?: string | null
  hostname?: string | null
  os_info?: string | null
  device_id?: string | null
  ai_tool?: string | null
  client_version?: string | null
  client_ip?: string | null
}

const CLIENT_LABELS: Record<string, string> = {
  "claude-code": "Claude Code", claude_code: "Claude Code", codex: "Codex", "codex-cli": "Codex",
  codex_cli: "Codex", copilot: "Copilot", cursor: "Cursor",
}

export function clientLabel(tool?: string | null, version?: string | null): string | null {
  if (!tool || tool === "unknown") return null
  const name = CLIENT_LABELS[tool] ?? tool
  return version ? `${name} ${version}` : name
}

export function shortSession(id?: string | null): string | null {
  return id ? `${id.slice(0, 6)}…` : null
}

export function activityHref(params: Record<string, string>): string {
  return `/logs/guard?${new URLSearchParams(params).toString()}`
}

/** "session abc123… on Sudhi-MBP (macOS 15) · Claude Code 2.1.3 · 73.x.x.x"; null when nothing is known. */
export function formatOriginLine(o: EventOrigin): string | null {
  const host = o.hostname ? `${o.hostname}${o.os_info ? ` (${o.os_info})` : ""}` : o.os_info ?? null
  const parts = [
    [o.hook_session_id ? `session ${shortSession(o.hook_session_id)}` : null, host ? `on ${host}` : null]
      .filter(Boolean).join(" "),
    clientLabel(o.ai_tool, o.client_version),
    o.client_ip,
  ].filter(Boolean)
  return parts.length ? parts.join(" · ") : null
}

const muted = { color: "var(--text-muted)" } as const
const cell = { fontSize: 11.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 } as const
const stop = (e: ReactMouseEvent) => e.stopPropagation()

/** Session id (short): click filters the feed to that session. */
export function SessionCell({ id }: { id?: string | null }) {
  if (!id) return <span style={{ ...cell, ...muted }}>—</span>
  return (
    <Link href={activityHref({ hook_session_id: id })} onClick={stop} className="mono" title={`Filter to session ${id}`}
      style={{ ...cell, color: "var(--accent-text)", textDecoration: "none", display: "block" }}>
      {shortSession(id)}
    </Link>
  )
}

/** Hostname: click filters the feed to that host. */
export function HostCell({ hostname }: { hostname?: string | null }) {
  if (!hostname) return <span style={{ ...cell, ...muted }}>—</span>
  return (
    <Link href={activityHref({ hostname })} onClick={stop} className="mono" title={`Filter to host ${hostname}`}
      style={{ ...cell, color: "var(--accent-text)", textDecoration: "none", display: "block" }}>
      {hostname}
    </Link>
  )
}

export function TextCell({ value }: { value?: string | null }) {
  return <span className="mono" style={{ ...cell, display: "block", ...(value ? { color: "var(--text-2)" } : muted) }}
    title={value ?? undefined}>{value || "—"}</span>
}
