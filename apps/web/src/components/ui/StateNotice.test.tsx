import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"
import { StateNotice, STATE_LABEL, type ConsoleState } from "./StateNotice"

describe("StateNotice", () => {
  it.each(Object.keys(STATE_LABEL) as ConsoleState[])("renders %s with a default label and data-state", state => {
    render(<StateNotice state={state} />)
    const el = document.querySelector(`[data-state="${state}"]`)!
    expect(el).toHaveTextContent(STATE_LABEL[state])
  })
  it("uses alert for failure and offline, status for stale", () => {
    const { rerender } = render(<StateNotice state="failure" />)
    expect(screen.getByRole("alert")).toBeInTheDocument()
    rerender(<StateNotice state="offline" />)
    expect(screen.getByRole("alert")).toBeInTheDocument()
    rerender(<StateNotice state="stale" />)
    expect(screen.getByRole("status")).toBeInTheDocument()
  })
  it("retry button is keyboard operable", async () => {
    const onRetry = vi.fn()
    render(<StateNotice state="failure" onRetry={onRetry} />)
    await userEvent.tab()
    await userEvent.keyboard("{Enter}")
    expect(onRetry).toHaveBeenCalledOnce()
  })
})
