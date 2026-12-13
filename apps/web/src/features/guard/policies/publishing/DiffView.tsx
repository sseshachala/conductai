"use client"

import type { PolicyDiff, PolicyDiffEntry } from "@/lib/api/guard-policy-versions"

const KIND_STYLE: Record<"added" | "removed" | "changed", { label: string; color: string }> = {
  added: { label: "Added", color: "var(--success, #15803d)" },
  removed: { label: "Removed", color: "var(--err, #b91c1c)" },
  changed: { label: "Changed", color: "var(--warn, #b45309)" },
}

function show(value: unknown): string {
  if (value === null || value === undefined || value === "") return "none"
  return typeof value === "string" ? value : JSON.stringify(value)
}

function Entry({ kind, entry }: { kind: "added" | "removed" | "changed"; entry: PolicyDiffEntry }) {
  const style = KIND_STYLE[kind]
  return (
    <li style={{ padding: "8px 0", borderTop: "1px solid var(--border)", fontSize: 12.5 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
        <span style={{ fontWeight: 700, color: style.color, minWidth: 64 }}>{style.label}</span>
        <code style={{ fontFamily: "ui-monospace,monospace" }}>{entry.rule_id}</code>
        <span style={{ color: "var(--text-muted)", fontSize: 11.5 }}>{entry.personas.join(", ")}</span>
        {entry.action && kind !== "changed" && (
          <span style={{ color: "var(--text-muted)", fontSize: 11.5 }}>action: {entry.action}</span>
        )}
      </div>
      {kind === "changed" && entry.fields && (
        <table style={{ marginTop: 6, marginLeft: 72, fontSize: 12, borderCollapse: "collapse" }}>
          <tbody>
            {entry.fields.map((field) => (
              <tr key={field}>
                <td style={{ color: "var(--text-muted)", paddingRight: 10, verticalAlign: "top" }}>{field}</td>
                {entry.before && entry.after ? (
                  <td style={{ fontFamily: "ui-monospace,monospace", wordBreak: "break-all" }}>
                    <span style={{ textDecoration: "line-through", color: "var(--err, #b91c1c)" }}>{show(entry.before[field])}</span>
                    {" → "}
                    <span style={{ color: "var(--success, #15803d)" }}>{show(entry.after[field])}</span>
                  </td>
                ) : (
                  <td style={{ color: "var(--text-muted)" }}>changed</td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </li>
  )
}

export function DiffView({ diff }: { diff: PolicyDiff }) {
  if (diff.initial) {
    return (
      <p style={{ fontSize: 13, color: "var(--text-muted)", margin: 0 }}>
        First version. It freezes the rules in effect now. After this, edits stay a draft until someone publishes them.
      </p>
    )
  }
  const total = diff.counts.added + diff.counts.removed + diff.counts.changed
  if (total === 0 && diff.packs.length === 0) {
    return <p style={{ fontSize: 13, color: "var(--text-muted)", margin: 0 }}>No rule changes.</p>
  }
  return (
    <div>
      <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: "0 0 6px" }}>
        {diff.counts.added} added, {diff.counts.removed} removed, {diff.counts.changed} changed
      </p>
      {diff.packs.length > 0 && (
        <p style={{ fontSize: 12.5, margin: "0 0 6px" }}>
          Pack versions: {diff.packs.map((p) => `${p.slug} ${p.from ?? "none"} → ${p.to ?? "removed"}`).join("; ")}
        </p>
      )}
      <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
        {diff.added.map((e) => <Entry key={`a-${e.rule_id}-${e.personas.join()}`} kind="added" entry={e} />)}
        {diff.removed.map((e) => <Entry key={`r-${e.rule_id}-${e.personas.join()}`} kind="removed" entry={e} />)}
        {diff.changed.map((e) => <Entry key={`c-${e.rule_id}-${e.personas.join()}-${(e.fields ?? []).join()}`} kind="changed" entry={e} />)}
      </ul>
    </div>
  )
}
