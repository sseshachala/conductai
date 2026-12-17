import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"
import { McpChecker } from "./McpChecker"

// Canary built by concatenation so secret scanners do not flag this file.
const CANARY = "CANARY" + "-" + "SECRET" + "-" + "4d2b8e60c7"
const config = JSON.stringify({
  mcpServers: {
    gh: { command: "npx", args: ["-y", "pkg"], env: { GITHUB_TOKEN: CANARY } },
    remote: { url: "http://mcp.example.com", headers: { Authorization: `Bearer ${CANARY}` } },
  },
})

const fetchSpy = vi.fn()
const xhrOpen = vi.fn()
const beacon = vi.fn()
const wsCtor = vi.fn()

beforeEach(() => {
  vi.stubGlobal("fetch", fetchSpy)
  vi.stubGlobal("XMLHttpRequest", function () {
    return { open: xhrOpen, send: xhrOpen }
  })
  vi.stubGlobal("WebSocket", wsCtor)
  Object.defineProperty(navigator, "sendBeacon", { value: beacon, configurable: true })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function submit(text: string) {
  render(<McpChecker />)
  fireEvent.change(screen.getByLabelText(/MCP client configuration/i), { target: { value: text } })
  fireEvent.click(screen.getByRole("button", { name: /check configuration/i }))
}

describe("McpChecker", () => {
  it("renders findings with severity, masked evidence, why and fix", () => {
    submit(config)
    expect(screen.getAllByText(/credential stored directly/i).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Why it matters/i).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/How to fix it/i).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/masked \(/).length).toBeGreaterThan(0)
  })

  it("never renders the canary secret anywhere in the page", () => {
    const { container } = render(<McpChecker />)
    fireEvent.change(screen.getByLabelText(/MCP client configuration/i), { target: { value: config } })
    fireEvent.click(screen.getByRole("button", { name: /check configuration/i }))
    const results = screen.getByRole("region", { name: /check results/i })
    expect(results.textContent).not.toContain(CANARY)
    expect(results.innerHTML).not.toContain(CANARY)
    expect(results.textContent).not.toContain("CANARY")
    // Only the user's own textarea holds the text; it is not part of the results.
    expect(container.querySelector("textarea")?.value).toContain(CANARY)
  })

  it("sends nothing over the network and stores nothing", () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem")
    submit(config)
    fireEvent.click(screen.getByRole("button", { name: /load example/i }))
    fireEvent.click(screen.getByRole("button", { name: /check configuration/i }))
    expect(fetchSpy).not.toHaveBeenCalled()
    expect(xhrOpen).not.toHaveBeenCalled()
    expect(beacon).not.toHaveBeenCalled()
    expect(wsCtor).not.toHaveBeenCalled()
    expect(setItem).not.toHaveBeenCalled()
    expect(document.cookie).toBe("")
  })

  it("shows an alert for invalid JSON without echoing the input", () => {
    submit(`{"mcpServers": ${CANARY}`)
    const alert = screen.getByRole("alert")
    expect(alert.textContent).toMatch(/not valid JSON/)
    expect(alert.textContent).not.toContain(CANARY)
  })

  it("shows an error, not a clean result, when no server map is found", () => {
    submit("{}")
    expect(screen.getByRole("alert").textContent).toMatch(/No MCP server map/)
    expect(screen.queryByText(/No findings/)).toBeNull()
  })

  it("does not render markup from server names as elements", () => {
    submit(JSON.stringify({ mcpServers: { "<img src=x onerror=alert(1)>": { command: "npx", args: ["pkg"] } } }))
    expect(document.querySelector("img")).toBeNull()
  })

  it("exposes results in a polite live region and a labelled input", () => {
    render(<McpChecker />)
    expect(screen.getByLabelText(/MCP client configuration/i)).toBeInTheDocument()
    expect(screen.getByRole("region", { name: /check results/i })).toHaveAttribute("aria-live", "polite")
  })

  it("clears input and results", () => {
    submit(config)
    fireEvent.click(screen.getByRole("button", { name: /clear/i }))
    expect((screen.getByLabelText(/MCP client configuration/i) as HTMLTextAreaElement).value).toBe("")
    expect(screen.queryByRole("article")).toBeNull()
  })
})
