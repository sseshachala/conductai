import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { GroupedNav, type GroupedNavProps } from "./GroupedNav"
import { NAV_GROUPS_STORAGE_KEY } from "@/lib/navigation/navGroups"
import { CORE_ITEMS } from "@/lib/navigation/navGroups"
import { SideNavItem } from "./nav-items"

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}))

function renderNav(over: Partial<GroupedNavProps> = {}) {
  const props: GroupedNavProps = {
    pathname: "/dashboard", collapsed: false, role: "admin", guardEnabled: true, canSeeProjects: true,
    renderCore: id => (
      <li><SideNavItem href={CORE_ITEMS[id].href} label={CORE_ITEMS[id].label} icon={null} active={false} collapsed={over.collapsed ?? false} /></li>
    ),
    ...over,
  }
  return render(<GroupedNav {...props} />)
}
const header = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name}`) })

let store: Map<string, string>
beforeEach(() => {
  store = new Map()
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
    clear: () => store.clear(),
  })
})

describe("GroupedNav", () => {
  it("defaults to Security expanded and other groups collapsed (hidden but present with counts)", () => {
    renderNav()
    expect(header("Security")).toHaveAttribute("aria-expanded", "true")
    expect(header("Build")).toHaveAttribute("aria-expanded", "false")
    expect(screen.getByRole("link", { name: "Guard" })).toBeVisible()
    expect(screen.queryByRole("link", { name: "Workflows" })).toBeNull() // hidden list is not in the a11y tree
    expect(within(header("Build")).getByLabelText("3 items")).toBeInTheDocument()
  })

  it("links Overview and Settings outside any group", () => {
    renderNav()
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("href", "/dashboard")
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings")
  })

  it("wires aria-controls to the list it toggles", () => {
    renderNav()
    const id = header("Security").getAttribute("aria-controls")!
    expect(document.getElementById(id)).toContainElement(screen.getByRole("link", { name: "Guard" }))
  })

  it("toggles with click and keyboard, and persists per group", async () => {
    const user = userEvent.setup()
    renderNav()
    await user.click(header("Build"))
    expect(header("Build")).toHaveAttribute("aria-expanded", "true")
    expect(screen.getByRole("link", { name: "Workflows" })).toBeInTheDocument()
    header("Security").focus()
    await user.keyboard("{Enter}")
    expect(header("Security")).toHaveAttribute("aria-expanded", "false")
    expect(JSON.parse(store.get(NAV_GROUPS_STORAGE_KEY)!)).toEqual({ build: true, security: false })
  })

  it("restores persisted state on mount", async () => {
    store.set(NAV_GROUPS_STORAGE_KEY, JSON.stringify({ build: true, security: false }))
    renderNav()
    expect(await screen.findByRole("button", { name: /^Build/, expanded: true })).toBeInTheDocument()
    expect(header("Security")).toHaveAttribute("aria-expanded", "false")
  })

  it("ignores corrupt stored state", () => {
    store.set(NAV_GROUPS_STORAGE_KEY, "{nope")
    renderNav()
    expect(header("Security")).toHaveAttribute("aria-expanded", "true")
  })

  it("forces the active group open even if stored collapsed", async () => {
    store.set(NAV_GROUPS_STORAGE_KEY, JSON.stringify({ build: false }))
    renderNav({ pathname: "/workflows/1", renderCore: id => <li><a href={CORE_ITEMS[id].href}>{CORE_ITEMS[id].label}</a></li> })
    expect(await screen.findByRole("button", { name: /^Build/, expanded: true })).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Workflows" })).toBeInTheDocument()
  })

  it("hides a group entirely when none of its items are visible, and never shows unauthorised items", () => {
    renderNav({ role: "viewer", guardEnabled: false, canSeeProjects: false })
    expect(screen.queryByRole("link", { name: "Discover" })).toBeNull()
    expect(screen.queryByRole("link", { name: "Governance" })).toBeNull()
    const security = screen.getByRole("button", { name: /^Security/ })
    expect(security).toBeInTheDocument()
  })

  it("drops a group whose items are all hidden", () => {
    renderNav({
      role: "viewer", guardEnabled: true, canSeeProjects: false,
      groups: [{ id: "build", label: "Build", defaultExpanded: true, items: [{ kind: "core", id: "projects" }] }],
    })
    expect(screen.queryByRole("button", { name: /^Build/ })).toBeNull()
  })

  it("keeps Sentinel (Preview) and Validate (Planned) non-clickable and last in Security", () => {
    renderNav()
    const list = document.getElementById(header("Security").getAttribute("aria-controls")!)!
    const rows = within(list).getAllByRole("listitem").map(li => li.textContent)
    expect(rows.slice(-2)).toEqual(["SentinelPreview", "ValidatePlanned"])
    expect(screen.queryByRole("link", { name: /sentinel|validate/i })).toBeNull()
  })

  it("marks only the current module with aria-current=page", () => {
    renderNav({ pathname: "/theguard/discovery" })
    const current = screen.getAllByRole("link").filter(l => l.getAttribute("aria-current") === "page")
    expect(current.map(l => l.textContent)).toEqual(["Discover"])
  })

  it("collapsed sidebar: no group header text or buttons, dividers between groups, labels kept", () => {
    renderNav({ collapsed: true })
    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.queryByText("Security")).toBeNull()
    // one divider before each of 4 groups + one before pinned Settings
    expect(screen.getAllByRole("separator")).toHaveLength(5)
    expect(screen.getByRole("link", { name: "Workflows" })).toBeInTheDocument() // all items shown regardless of group state
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("title", "Settings")
    expect(screen.getByText("Sentinel (Preview)")).toBeInTheDocument()
  })

  it("tab order is header then its links (Preview/Planned skipped)", async () => {
    const user = userEvent.setup()
    renderNav()
    await user.tab()
    expect(screen.getByRole("link", { name: "Overview" })).toHaveFocus()
    await user.tab()
    expect(header("Security")).toHaveFocus()
    await user.tab()
    expect(screen.getByRole("link", { name: "Discover" })).toHaveFocus()
  })
})
