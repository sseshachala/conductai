import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"
import { GuardUnavailableNotice, StaleNotice } from "./OverviewNotices"

describe("OverviewNotices", () => {
  it("stale notice is a status region, states the time and retries", async () => {
    const onRetry = vi.fn()
    render(<StaleNotice lastUpdated="09:41" onRetry={onRetry} />)
    const region = screen.getByRole("status")
    expect(region).toHaveTextContent("out of date")
    expect(region).toHaveTextContent("09:41")
    await userEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(onRetry).toHaveBeenCalledOnce()
  })
  it("guard-unavailable notice says protection is unknown", () => {
    render(<GuardUnavailableNotice />)
    expect(screen.getByRole("status")).toHaveTextContent(/unavailable, not zero/)
    expect(screen.getByRole("status")).toHaveTextContent(/unknown/)
  })
})
