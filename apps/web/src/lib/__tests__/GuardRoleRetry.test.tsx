import { describe, it, expect, vi, beforeEach, afterEach } from "vitest"
import { render, fireEvent, act } from "@testing-library/react"
import { screen } from "@testing-library/dom"
import { clearSharedCache } from "@/lib/api/sharedCache"
import { GuardRoleClerkProvider, useGuardRoleContext } from "../GuardRoleContext"
import { PermissionsScopeNotice } from "@/components/guard/common/PermissionsScopeNotice"

const mocks = vi.hoisted(() => ({
  auth: { getToken: vi.fn(), isLoaded: true, isSignedIn: true },
}))

vi.mock("@/lib/auth/client", () => ({
  useAuth: () => mocks.auth,
  useUser: () => ({ user: { primaryEmailAddress: { emailAddress: "admin@example.com" } } }),
}))
vi.mock("@/lib/WorkspaceContext", () => ({ useWorkspace: () => ({ activeWorkspace: { id: "ws-1" } }) }))

function Probe() {
  const { role, permissions, loading, error, refetch } = useGuardRoleContext()
  return (
    <div>
      <span data-testid="role">{role ?? "null"}</span>
      <span data-testid="state">{loading ? "loading" : error ? "error" : "ready"}</span>
      <PermissionsScopeNotice loading={loading} error={error} canViewAll={permissions.canViewAllActivity} onRetry={refetch} />
    </div>
  )
}

const ADMIN = { ok: true, json: async () => ({ role: "admin", permissions: ["guard.activity.view_all"] }) }
const OWN = "You can view your own activity only. Contact your admin to request broader access."
const ERR = "Couldn't load your permissions. Some views may be hidden."

const mount = () => render(<GuardRoleClerkProvider><Probe /></GuardRoleClerkProvider>)
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

describe("GuardRoleClerkProvider retry and error state", () => {
  const originalFetch = global.fetch
  beforeEach(() => {
    vi.useFakeTimers()
    clearSharedCache()
    mocks.auth.getToken = vi.fn().mockResolvedValue("tok")
    process.env.NEXT_PUBLIC_API_URL = "https://api.test"
  })
  afterEach(() => {
    vi.useRealTimers()
    global.fetch = originalFetch
  })

  it("retries after a timeout and ends with admin permissions and no notice", async () => {
    const f = vi.fn()
      .mockRejectedValueOnce(new DOMException("aborted", "AbortError"))
      .mockResolvedValueOnce(ADMIN)
    global.fetch = f as unknown as typeof fetch
    mount()
    await advance(0)
    expect(screen.getByTestId("state").textContent).toBe("loading")
    await advance(3000)
    expect(f).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId("state").textContent).toBe("ready")
    expect(screen.getByTestId("role").textContent).toBe("admin")
    expect(screen.queryByText(OWN)).toBeNull()
    expect(screen.queryByText(ERR)).toBeNull()
  })

  it("persistent failure gives error state and notice; Retry succeeds", async () => {
    const f = vi.fn().mockRejectedValue(new Error("network down"))
    global.fetch = f as unknown as typeof fetch
    mount()
    await advance(10_000)
    expect(f).toHaveBeenCalledTimes(3)
    expect(screen.getByTestId("state").textContent).toBe("error")
    expect(screen.getByText(ERR)).toBeTruthy()
    expect(screen.queryByText(OWN)).toBeNull()

    f.mockReset().mockResolvedValue(ADMIN)
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await advance(0)
    expect(screen.getByTestId("state").textContent).toBe("ready")
    expect(screen.getByTestId("role").textContent).toBe("admin")
    expect(screen.queryByText(ERR)).toBeNull()
  })

  it("does not retry 403 and goes straight to error", async () => {
    const f = vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({}) })
    global.fetch = f as unknown as typeof fetch
    mount()
    await advance(0)
    expect(f).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId("state").textContent).toBe("error")
  })

  it("retries 5xx", async () => {
    const f = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 503, json: async () => ({}) })
      .mockResolvedValueOnce(ADMIN)
    global.fetch = f as unknown as typeof fetch
    mount()
    await advance(3000)
    expect(f).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId("role").textContent).toBe("admin")
  })

  it("a successful viewer response shows the own-activity notice, not the error", async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true, json: async () => ({ role: "developer", permissions: ["guard.activity.view_own"] }),
    }) as unknown as typeof fetch
    mount()
    await advance(0)
    expect(screen.getByTestId("state").textContent).toBe("ready")
    expect(screen.getByText(OWN)).toBeTruthy()
    expect(screen.queryByText(ERR)).toBeNull()
  })

  it("a failed fetch is not cached: remount refetches", async () => {
    const f = vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({}) })
    global.fetch = f as unknown as typeof fetch
    const first = mount()
    await advance(0)
    first.unmount()
    f.mockResolvedValue(ADMIN)
    mount()
    await advance(0)
    expect(f).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId("role").textContent).toBe("admin")
  })

  it("refetches on window focus while in the error state", async () => {
    const f = vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({}) })
    global.fetch = f as unknown as typeof fetch
    mount()
    await advance(0)
    f.mockResolvedValue(ADMIN)
    act(() => { window.dispatchEvent(new Event("focus")) })
    await advance(0)
    expect(screen.getByTestId("role").textContent).toBe("admin")
  })
})
