import { describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { AddRuleModal, EMPTY_FORM, enforcementTarget, type AddRuleFormData } from "./AddRuleModal"

function openCustomForm() {
  const onSubmit = vi.fn<(data: AddRuleFormData) => Promise<void>>().mockResolvedValue(undefined)
  render(<AddRuleModal onClose={() => {}} onSubmit={onSubmit} submitting={false} />)
  fireEvent.click(screen.getByText(/Custom rule — start from scratch/))
  fireEvent.change(screen.getByPlaceholderText(String.raw`rm\s+-rf`), { target: { value: "CANARY" } })
  return onSubmit
}

describe("AddRuleModal enforcement target", () => {
  it("offers a response gate that saves the gateway persona with gates=[response]", async () => {
    const onSubmit = openCustomForm()
    const response = screen.getByRole("button", { name: /Response gate/ })
    fireEvent.click(response)
    expect(response).toHaveAttribute("aria-pressed", "true")
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ persona: "gateway", gates: ["response"], match_pattern: "CANARY" })
  })

  it("keeps Agent and Gateway (prompt) behaviour: no explicit gates", async () => {
    const onSubmit = openCustomForm()
    fireEvent.click(screen.getByRole("button", { name: /Response gate/ }))
    fireEvent.click(screen.getByRole("button", { name: /^Gateway/ }))
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ persona: "proxy", gates: [] })
  })

  it("maps stored persona and gates back to the selected target", () => {
    expect(enforcementTarget(EMPTY_FORM)).toBe("agent")
    expect(enforcementTarget({ persona: "proxy", gates: [] })).toBe("prompt")
    expect(enforcementTarget({ persona: "gateway", gates: [] })).toBe("prompt")
    expect(enforcementTarget({ persona: "gateway", gates: ["response"] })).toBe("response")
  })
})
