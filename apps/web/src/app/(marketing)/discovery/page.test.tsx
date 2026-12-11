import { describe, expect, it } from "vitest"
import { render, screen } from "@testing-library/react"

import DiscoveryPage from "./page"
import { LOCAL_SCAN_CLIENTS, LOCAL_SCAN_COMMANDS } from "@/components/marketing/discovery/localScanContent"

describe("public discovery page", () => {
  it("presents the account-free local scan commands", () => {
    render(<DiscoveryPage />)
    expect(screen.getByRole("heading", { level: 1 })).toBeInTheDocument()
    expect(screen.getByLabelText("Install and scan commands").textContent).toBe(
      `${LOCAL_SCAN_COMMANDS.install}\n${LOCAL_SCAN_COMMANDS.scan}`,
    )
    expect(screen.getByRole("button", { name: /copy install and scan commands/i })).toBeInTheDocument()
    expect(screen.getAllByText(/no account/i).length).toBeGreaterThan(0)
  })

  it("lists supported clients and coverage limitations", () => {
    render(<DiscoveryPage />)
    for (const client of LOCAL_SCAN_CLIENTS) expect(screen.getAllByText(client).length).toBeGreaterThan(0)
    expect(screen.getByText(/empty findings list does not establish security/i)).toBeInTheDocument()
  })
})
