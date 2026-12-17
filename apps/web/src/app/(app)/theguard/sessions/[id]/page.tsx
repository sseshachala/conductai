"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { useParams } from "next/navigation"
import AppShell from "@/components/AppShell"
import { GuardShell } from "@/components/guard/GuardShell"
import { GuardPageHeader } from "@/components/guard/common"
import { DecisionBadge } from "@/components/guard/DecisionBadge"
import { activityHref, clientLabel, formatOriginLine } from "@/components/guard/activity-row/origin"
import { useAuthFetch } from "@/hooks/useAuthFetch"
import { API } from "@/lib/api"

interface SessionOrigin {
  hook_session_id: string
  origin: {
    hostname: string | null; os_info: string | null; device_id: string | null
    client_version: string | null; client_ip: string | null; ai_tool: string | null
  }
  user_email: string | null
  first_seen: string
  last_seen: string
  event_count: number
  sources: Record<string, number>
  events: Array<{
    id: string; ts: string; source: string; tool_call: string | null
    provider: string | null; model: string | null; decision: string; rule_id: string | null
  }>
}

/** One session: where it ran, with gateway requests and tool calls interleaved by time. */
export default function SessionPage() {
  const params = useParams()
  const id = typeof params?.id === "string" ? decodeURIComponent(params.id) : ""
  return <AppShell><SessionContent id={id} /></AppShell>
}

function SessionContent({ id }: { id: string }) {
  const { authFetch } = useAuthFetch()
  const [data, setData] = useState<SessionOrigin | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    let active = true
    authFetch(`${API}/guard/events/sessions/${encodeURIComponent(id)}/origin`)
      .then(async r => {
        if (r.status === 404) throw new Error("No events found for this session.")
        if (!r.ok) throw new Error("Unable to load session.")
        return r.json()
      })
      .then(d => { if (active) setData(d) })
      .catch(e => { if (active) setError(e instanceof Error ? e.message : "Unable to load session.") })
    return () => { active = false }
  }, [authFetch, id])

  const o = data?.origin
  return (
    <GuardShell>
      <GuardPageHeader title="Session" description={formatOriginLine({ hook_session_id: id, ...(o ?? {}) }) ?? id} />
      {error && <p role="alert" style={{ color: "var(--err)" }}>{error}</p>}
      {data && o && (
        <>
          <dl className="card" style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "6px 16px", padding: 16, fontSize: 13, margin: "0 0 16px" }}>
            <dt>Session</dt><dd className="mono" style={{ margin: 0, wordBreak: "break-all" }}>{data.hook_session_id}</dd>
            <dt>Host</dt><dd style={{ margin: 0 }}>{o.hostname ?? "—"}</dd>
            <dt>OS</dt><dd style={{ margin: 0 }}>{o.os_info ?? "—"}</dd>
            <dt>Client</dt><dd style={{ margin: 0 }}>{clientLabel(o.ai_tool, o.client_version) ?? "—"}</dd>
            <dt>IP</dt><dd className="mono" style={{ margin: 0 }}>{o.client_ip ?? "—"}</dd>
            <dt>Device</dt>
            <dd style={{ margin: 0 }}>{o.device_id
              ? <Link href={activityHref({ device_id: o.device_id })} className="mono">{o.device_id}</Link> : "—"}</dd>
            <dt>User</dt><dd style={{ margin: 0 }}>{data.user_email ?? "—"}</dd>
            <dt>Active</dt><dd style={{ margin: 0 }}>{new Date(data.first_seen).toLocaleString()} to {new Date(data.last_seen).toLocaleString()}</dd>
            <dt>Events</dt>
            <dd style={{ margin: 0 }}>{data.event_count}
              {" ("}{Object.entries(data.sources).map(([k, n]) => `${n} ${k}`).join(", ")}{")"}
              {" · "}<Link href={activityHref({ hook_session_id: data.hook_session_id })}>Open in Activity</Link></dd>
          </dl>
          <div className="card" style={{ overflow: "hidden" }}>
            {data.events.map((e, i) => (
              <div key={e.id} data-testid="session-event" style={{
                display: "grid", gridTemplateColumns: "150px 90px 1fr 110px", gap: 12, padding: "8px 16px",
                borderTop: i ? "1px solid var(--border)" : "none", fontSize: 12, alignItems: "center",
              }}>
                <span className="mono" style={{ color: "var(--text-muted)" }}>{new Date(e.ts).toLocaleTimeString()}</span>
                <span>{e.source === "gateway" ? "Gateway" : e.source === "mcp" ? "MCP" : "Tool call"}</span>
                <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {e.source === "gateway" && e.provider ? `${e.provider}/${e.model ?? "?"}` : e.tool_call ?? "—"}
                  {e.rule_id ? ` · ${e.rule_id}` : ""}
                </span>
                <DecisionBadge decision={e.decision} />
              </div>
            ))}
          </div>
        </>
      )}
    </GuardShell>
  )
}
