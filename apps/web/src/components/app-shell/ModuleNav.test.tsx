import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"
import { ModuleNav } from "./ModuleNav"

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}))

function renderNav(over: Partial<React.ComponentProps<typeof ModuleNav>> = {}) {
  return render(<ModuleNav pathname="/dashboard" collapsed={false} role="admin" guardEnabled {...over} />)
}

describe("ModuleNav", () => {
  it("exposes a labelled list landmark", () => {
    renderNav()
    expect(screen.getByRole("list", { name: "Console modules" })).toBeInTheDocument()
  })

  it("marks only the current module with aria-current=page", () => {
    renderNav({ pathname: "/theguard/discovery" })
    const current = screen.getAllByRole("link").filter(l => l.getAttribute("aria-current") === "page")
    expect(current.map(l => l.textContent)).toEqual(["Discover"])
  })

  it("labels Sentinel as Preview and Validate as Planned, without links", () => {
    renderNav()
    const sentinel = screen.getByText("Sentinel").closest("li")!
    const validate = screen.getByText("Validate").closest("li")!
    expect(within(sentinel).getByText("Preview")).toBeInTheDocument()
    expect(within(validate).getByText("Planned")).toBeInTheDocument()
    expect(within(sentinel).queryByRole("link")).toBeNull()
    expect(within(validate).queryByRole("link")).toBeNull()
    expect(screen.queryByRole("link", { name: /sentinel|validate/i })).toBeNull()
  })

  it("links available modules to existing routes", () => {
    renderNav()
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("href", "/dashboard")
    expect(screen.getByRole("link", { name: "Guard" })).toHaveAttribute("href", "/theguard")
    expect(screen.getByRole("link", { name: "MCP Security" })).toHaveAttribute("href", "/integrations")
    expect(screen.getByRole("link", { name: "Identity" })).toHaveAttribute("href", "/agent-identity")
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings")
  })

  it("hides Guard-backed modules for a viewer and when Guard is off", () => {
    const { unmount } = renderNav({ role: "viewer" })
    expect(screen.queryByRole("link", { name: "Discover" })).toBeNull()
    expect(screen.queryByRole("link", { name: "Assurance" })).toBeNull()
    expect(screen.getByRole("link", { name: "Guard" })).toBeInTheDocument()
    unmount()
    renderNav({ guardEnabled: false })
    expect(screen.queryByRole("link", { name: "Guard" })).toBeNull()
    expect(screen.getByText("Sentinel")).toBeInTheDocument()
  })

  it("keeps collapsed Preview/Planned status available to assistive tech", () => {
    renderNav({ collapsed: true })
    expect(screen.getByText("Sentinel (Preview)")).toBeInTheDocument()
  })

  it("is keyboard navigable: Tab visits links only, skipping Preview/Planned rows", async () => {
    const user = userEvent.setup()
    renderNav()
    await user.tab()
    expect(screen.getByRole("link", { name: "Overview" })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole("link", { name: "Discover" })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole("link", { name: "Guard" })).toHaveFocus()
  })
})
