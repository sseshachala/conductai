import type { Severity } from "@/lib/mcp-checker/constants"

export const SAMPLE_CONFIG = `{
  "mcpServers": {
    "github": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "example-not-a-real-token" }
    },
    "files": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem@1.0.0", "/"]
    },
    "docs": { "url": "http://docs.example.com/mcp" }
  }
}`

export const SEVERITY_STYLES: Record<Severity, string> = {
  high: "bg-red-50 text-red-800 border-red-200",
  medium: "bg-amber-50 text-amber-900 border-amber-200",
  low: "bg-stone-100 text-stone-800 border-stone-300",
}

export const LOCAL_INSTALL_COMMAND = "pip install conduct-cli"
export const LOCAL_SCAN_COMMAND = "conduct scan"
export const GUARD_PROTECT_COMMAND = "conduct guard tool setup --tool claude-code"
