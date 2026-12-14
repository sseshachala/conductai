import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import type { PolicyPublishState } from "@/lib/api/guard-policy-versions"

const authFetch = vi.fn()
vi.mock("@/hooks/useAuthFetch", () => ({ useAuthFetch: () => ({ authFetch }) }))

import { PolicyPublishPanel } from "./PolicyPublishPanel"

function respond(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }))
}

const published = {
  version: 3, source: "publish", based_on_version: 2, rolled_back_from: null, published_by: "user_1",
  published_by_email: "sec@example.com", published_at: "2026-12-12T10:00:00Z", note: null,
  content_hash: "a".repeat(64), diff_summary: { counts: { added: 1, removed: 0, changed: 0 } },
}

function state(over: Partial<PolicyPublishState> = {}): PolicyPublishState {
  return {
    mode: "reviewed", published: published as PolicyPublishState["published"], effective_policy_hash: "v3-abc",
    draft_hash: "b".repeat(64), base_version: 3, draft_has_changes: true, stale_clients: 1,
    clients: [{ client_key: "agent:1", client_kind: "hook", label: "dev laptop", policy_version: 2,
      policy_hash: "v2-x", synced_at: "2026-12-12T09:00:00Z", status: "stale" }],
    ...over,
  }
}

const diff = {
  mode: "reviewed", base_version: 3, draft_hash: "b".repeat(64), has_changes: true,
  diff: { initial: false, added: [{ rule_id: "no-prod-deploy", personas: ["agent"], action: "block" }],
    removed: [], changed: [], packs: [], counts: { added: 1, removed: 0, changed: 0 } },
}

describe("PolicyPublishPanel", () => {
  beforeEach(() => { authFetch.mockReset() })

  it("shows draft, review and live stages with the pending changes and stale clients", async () => {
    authFetch.mockImplementation((url: string) => respond(200, url.includes("/draft-diff") ? diff : state()))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    expect(await screen.findByText("Version 3")).toBeTruthy()
    expect(await screen.findByText("1 change")).toBeTruthy()
    expect(screen.getByText(/1 added · 0 removed · 0 changed/)).toBeTruthy()
    expect(screen.getByText(/Clients still enforce version 3/)).toBeTruthy()
    fireEvent.click(screen.getByText("1 of 1 client out of date"))
    expect(screen.getByText("dev laptop")).toBeTruthy()
    expect(screen.getByText("out of date")).toBeTruthy()
  })

  it("names auto-token clients by their owner's email, not the sign-in user id", async () => {
    const autoLabel = "user_" + "Ab12".repeat(6) + " (auto)"
    authFetch.mockImplementation(() => respond(200, state({ clients: [
      { client_key: "agent:1", client_kind: "hook", label: autoLabel, owner_email: "dev@example.com",
        policy_version: 2, policy_hash: "v2-x", synced_at: "2026-12-12T09:00:00Z", status: "stale" },
      { client_key: "agent:2", client_kind: "hook", label: autoLabel, owner_email: null,
        policy_version: 2, policy_hash: "v2-x", synced_at: "2026-12-12T09:00:00Z", status: "current" },
    ] })))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    fireEvent.click(await screen.findByText("1 of 2 clients out of date"))
    expect(screen.getByText("dev@example.com")).toBeTruthy()
    expect(screen.getByText("Unknown member")).toBeTruthy()
    expect(screen.queryByText(autoLabel)).toBeNull()
  })

  it("explains why publish is disabled when the draft matches the published version", async () => {
    authFetch.mockImplementation(() => respond(200, state({ draft_has_changes: false, stale_clients: 0, clients: [] })))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    const button = await screen.findByRole("button", { name: "Review and publish" })
    expect((button as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText("No changes")).toBeTruthy()
    expect(screen.queryByText(/Clients still enforce/)).toBeNull()
  })

  it("disables publish without the publish permission", async () => {
    authFetch.mockImplementation(() => respond(200, state()))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish={false} refreshToken={0} />)
    const button = await screen.findByRole("button", { name: "Review and publish" })
    expect((button as HTMLButtonElement).disabled).toBe(true)
    expect(button.getAttribute("title")).toContain("guard.policies.publish")
  })

  it("explains direct mode before the first version", async () => {
    authFetch.mockImplementation(() => respond(200, state({ mode: "direct", published: null, base_version: 0,
      draft_has_changes: false, stale_clients: 0, clients: [] })))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    expect(await screen.findByText("Live editing")).toBeTruthy()
    expect((screen.getByRole("button", { name: "Turn on review" }) as HTMLButtonElement).disabled).toBe(false)
  })

  it("shows a 403 without leaking state", async () => {
    authFetch.mockImplementation(() => respond(403, { detail: "Permission denied: guard.policies.view" }))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    expect(await screen.findByText("You do not have access to policy version state.")).toBeTruthy()
  })

  it("reviews the diff, publishes with the reviewed hash and surfaces a stale-review conflict", async () => {
    const posts: unknown[] = []
    authFetch.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes("/publish-state")) return respond(200, state())
      if (url.includes("/draft-diff")) return respond(200, diff)
      if (url.includes("/policies/publish")) {
        posts.push(JSON.parse(String(init?.body)))
        return respond(409, { detail: { code: "draft_changed", message: "The draft changed after it was reviewed.", current_version: 3 } })
      }
      return respond(404, {})
    })
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    fireEvent.click(await screen.findByRole("button", { name: "Review and publish" }))
    expect(await screen.findByText("no-prod-deploy")).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Publish version 4" }))
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("draft changed"))
    expect(posts).toEqual([{ base_version: 3, draft_hash: "b".repeat(64) }])
    expect(screen.getByRole("button", { name: "Reload diff" })).toBeTruthy()
  })
  it("discards the draft after an inline confirmation and reloads the rules", async () => {
    const posts: { url: string; body: unknown }[] = []
    const reloaded = vi.fn()
    authFetch.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes("/draft/discard")) {
        posts.push({ url, body: JSON.parse(String(init?.body)) })
        return respond(200, { discarded: { added: 1, removed: 0, changed: 0 }, matches_published: true, remaining_changes: 0 })
      }
      return respond(200, url.includes("/draft-diff") ? diff : state())
    })
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish canEdit refreshToken={0} onDraftDiscarded={reloaded} />)
    fireEvent.click(await screen.findByRole("button", { name: "Discard draft" }))
    expect(posts).toEqual([])
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }))
    await waitFor(() => expect(reloaded).toHaveBeenCalled())
    expect(posts[0].body).toEqual({ base_version: 3, draft_hash: "b".repeat(64) })
    expect(await screen.findByText(/Draft discarded/)).toBeTruthy()
  })

  it("hides discard without edit permission", async () => {
    authFetch.mockImplementation((url: string) => respond(200, url.includes("/draft-diff") ? diff : state()))
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    await screen.findByText("Version 3")
    expect(screen.queryByRole("button", { name: "Discard draft" })).toBeNull()
  })

  it("undoes the last publish by rolling back to the previous version", async () => {
    const posts: string[] = []
    authFetch.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes("/rollback")) {
        posts.push(url + " " + String(init?.body))
        return respond(201, { version: { ...published, version: 4, source: "rollback" }, effective_policy_hash: "v4" })
      }
      return respond(200, url.includes("/draft-diff") ? diff : state({ draft_has_changes: false }))
    })
    render(<PolicyPublishPanel workspaceId="ws-1" canPublish refreshToken={0} />)
    fireEvent.click(await screen.findByRole("button", { name: "Undo last publish" }))
    fireEvent.click(screen.getByRole("button", { name: "Go back to version 2" }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]).toContain("/versions/2/rollback")
    expect(posts[0]).toContain('"base_version":3')
    expect(await screen.findByText(/Version 4 published \(copy of version 2\)/)).toBeTruthy()
  })
})

