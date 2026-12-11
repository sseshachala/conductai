"use client"

import { useState } from "react"
import { Check, Copy } from "lucide-react"

/** Dark code block with an accessible copy button; text is selectable without JavaScript. */
export function CopyableCommands({ commands, label }: { commands: string; label: string }) {
  const [copied, setCopied] = useState(false)

  async function copy() {
    try {
      await navigator.clipboard.writeText(commands)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  return (
    <div className="relative">
      <pre tabIndex={0} aria-label={label} className="overflow-x-auto whitespace-pre rounded-lg bg-stone-900 p-4 pr-14 text-sm leading-8 text-emerald-300"><code>{commands}</code></pre>
      <button
        type="button"
        onClick={copy}
        aria-label={`Copy ${label.toLowerCase()}`}
        className="absolute right-2 top-2 inline-flex h-11 w-11 items-center justify-center rounded-md text-stone-300 hover:bg-stone-800 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400"
      >
        {copied ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}
      </button>
      <span role="status" className="sr-only">{copied ? "Copied to clipboard" : ""}</span>
    </div>
  )
}
