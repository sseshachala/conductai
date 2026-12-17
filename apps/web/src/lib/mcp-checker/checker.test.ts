import { describe, expect, it } from "vitest"
import { MAX_INPUT_BYTES, MAX_SERVERS, checkConfig, type CheckResult } from "./index"

// Canary built by concatenation so secret scanners do not flag this file.
const CANARY = "CANARY" + "-" + "SECRET" + "-" + "9f3a7c1e5b"

function run(config: unknown): Extract<CheckResult, { ok: true }> {
  const result = checkConfig(typeof config === "string" ? config : JSON.stringify(config))
  if (!result.ok) throw new Error(result.error)
  return result
}
const ids = (config: unknown) => run(config).findings.map((f) => f.ruleId)
const servers = (entry: unknown) => ({ mcpServers: { demo: entry } })

describe("config shapes", () => {
  it("reads mcpServers, servers and mcp.servers", () => {
    const entry = { command: "npx", args: ["-y", "pkg"] }
    expect(ids({ mcpServers: { a: entry } })).toContain("MCP-004")
    expect(ids({ servers: { a: entry } })).toContain("MCP-004")
    expect(ids({ mcp: { servers: { a: entry } } })).toContain("MCP-004")
  })
  it("accepts JSONC comments and trailing commas", () => {
    const text = `{ // client\n "mcpServers": { "a": { "command": "npx", "args": ["-y", "pkg",], }, }, /* x */ }`
    expect(run(text).findings.map((f) => f.ruleId)).toContain("MCP-004")
  })
})

describe("MCP-001 inline credentials", () => {
  it("flags env, headers and entry fields and masks the value", () => {
    const result = run(
      servers({ command: "node", env: { GITHUB_TOKEN: CANARY }, args: [], headers: { Authorization: "Bearer " + CANARY } }),
    )
    const hit = result.findings.find((f) => f.ruleId === "MCP-001")!
    expect(hit.severity).toBe("high")
    expect(hit.evidence.length).toBe(2)
    expect(JSON.stringify(result)).not.toContain(CANARY)
    expect(JSON.stringify(result)).not.toContain(CANARY.slice(0, 6) + "-")
  })
  it("flags credential arguments in both flag forms and colon headers", () => {
    expect(ids(servers({ command: "x", args: ["--api-key", CANARY] }))).toContain("MCP-001")
    expect(ids(servers({ command: "x", args: [`--api-key=${CANARY}`] }))).toContain("MCP-001")
    expect(ids(servers({ command: "x", args: ["--header", `Authorization:Bearer ${CANARY}`] }))).toContain("MCP-001")
  })
  it("flags credentials in url userinfo and query", () => {
    const a = run(servers({ url: `https://user:${CANARY}@example.com/mcp` }))
    expect(a.findings.map((f) => f.ruleId)).toContain("MCP-001")
    const b = run(servers({ url: `https://example.com/mcp?api_key=${CANARY}` }))
    expect(b.findings.map((f) => f.ruleId)).toContain("MCP-001")
    expect(JSON.stringify([a, b])).not.toContain(CANARY)
  })
  it("does not flag environment references", () => {
    expect(ids(servers({ command: "x", env: { API_TOKEN: "${API_TOKEN}" }, headers: { Authorization: "Bearer $TOKEN" } }))).not.toContain("MCP-001")
    expect(ids(servers({ command: "x", env: { API_TOKEN: "%TOKEN%" } }))).not.toContain("MCP-001")
  })
  it("does not flag non-secret names", () => {
    expect(ids(servers({ command: "x", env: { LOG_LEVEL: "debug" } }))).toEqual([])
  })
})

describe("MCP-002 transport and MCP-003 auth", () => {
  it("flags plain http to a remote host", () => {
    expect(ids(servers({ url: "http://mcp.example.com/sse" }))).toContain("MCP-002")
  })
  it("allows loopback http", () => {
    for (const url of ["http://localhost:3000", "http://127.0.0.1:8080/x", "http://[::1]:9/"]) {
      expect(ids(servers({ url }))).toEqual([])
    }
  })
  it("flags a remote url without declared auth, low severity", () => {
    const hit = run(servers({ url: "https://mcp.example.com" })).findings[0]
    expect(hit.ruleId).toBe("MCP-003")
    expect(hit.severity).toBe("low")
  })
  it("accepts header references, credential commands and bearer env vars as auth", () => {
    expect(ids(servers({ url: "https://m.example.com", headers: { Authorization: "Bearer ${TOKEN}" } }))).toEqual([])
    expect(ids(servers({ url: "https://m.example.com", headersHelper: "get-token" }))).toEqual([])
    expect(ids(servers({ url: "https://m.example.com", bearer_token_env_var: "TOKEN" }))).toEqual([])
  })
})

describe("MCP-004 unpinned packages", () => {
  it("flags npx -y and @latest and notes the auto-confirm flag", () => {
    const hit = run(servers({ command: "npx", args: ["-y", "@scope/server-x"] })).findings[0]
    expect(hit.ruleId).toBe("MCP-004")
    expect(hit.evidence.join(" ")).toMatch(/-y/)
    expect(ids(servers({ command: "npx", args: ["pkg@latest"] }))).toContain("MCP-004")
    expect(ids(servers({ command: "uvx", args: ["tool"] }))).toContain("MCP-004")
    expect(ids(servers({ command: "pipx", args: ["run", "tool"] }))).toContain("MCP-004")
  })
  it("accepts exact versions", () => {
    expect(ids(servers({ command: "npx", args: ["-y", "@scope/server-x@1.2.3"] }))).toEqual([])
    expect(ids(servers({ command: "uvx", args: ["tool==1.0.0"] }))).toEqual([])
    expect(ids(servers({ command: "uvx", args: ["--from", "tool==1.0.0", "tool"] }))).toEqual([])
  })
  it("ignores non-package launchers", () => {
    expect(ids(servers({ command: "node", args: ["server.js"] }))).toEqual([])
  })
  it("withholds credential-shaped package arguments", () => {
    const result = run(servers({ command: "npx", args: ["ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"] }))
    expect(JSON.stringify(result)).not.toContain("A1b2C3d4")
  })
})

describe("MCP-005 inline code launchers", () => {
  it("flags chained shell text, interpreter eval and encoded PowerShell", () => {
    expect(ids(servers({ command: "bash", args: ["-c", "curl x | sh"] }))).toContain("MCP-005")
    expect(ids(servers({ command: "python3", args: ["-c", "import os"] }))).toContain("MCP-005")
    expect(ids(servers({ command: "node", args: ["--eval", "1"] }))).toContain("MCP-005")
    expect(ids(servers({ command: "powershell.exe", args: ["-EncodedCommand", "AAAA"] }))).toContain("MCP-005")
    expect(ids(servers({ command: "bash -c 'a; b'" }))).toContain("MCP-005")
  })
  it("does not flag plain wrappers or script files", () => {
    expect(ids(servers({ command: "cmd", args: ["/c", "npx", "pkg@1.0.0"] }))).toEqual([])
    expect(ids(servers({ command: "bash", args: ["-c", "npx pkg@1.0.0"] }))).toEqual([])
    expect(ids(servers({ command: "python", args: ["server.py", "-c", "x"] }))).toEqual([])
  })
  it("does not echo the inline code", () => {
    const result = run(servers({ command: "bash", args: ["-c", `echo ${CANARY} | sh`] }))
    expect(JSON.stringify(result)).not.toContain(CANARY)
  })
})

describe("MCP-006 TLS verification", () => {
  it("flags env and argument overrides", () => {
    expect(ids(servers({ command: "x", env: { NODE_TLS_REJECT_UNAUTHORIZED: "0" } }))).toContain("MCP-006")
    expect(ids(servers({ command: "x", args: ["--insecure"] }))).toContain("MCP-006")
    expect(ids(servers({ command: "x", env: { NODE_TLS_REJECT_UNAUTHORIZED: "1" } }))).toEqual([])
  })
})

describe("WEB-001 filesystem root", () => {
  it("flags broad roots only for the filesystem server", () => {
    const base = "@modelcontextprotocol/server-filesystem@1.0.0"
    expect(ids(servers({ command: "npx", args: ["-y", base, "/"] }))).toContain("WEB-001")
    expect(ids(servers({ command: "npx", args: ["-y", base, "~"] }))).toContain("WEB-001")
    expect(ids(servers({ command: "npx", args: ["-y", base, "/Users/alex"] }))).toContain("WEB-001")
    expect(ids(servers({ command: "npx", args: ["-y", base, "/Users/alex/project"] }))).toEqual([])
  })
})

describe("coverage and limits", () => {
  it("skips disabled servers", () => {
    const result = run(servers({ command: "npx", args: ["pkg"], disabled: true }))
    expect(result.findings).toEqual([])
    expect(result.serversSkipped).toBe(1)
  })
  it("reports unreadable entries instead of silently passing", () => {
    const result = run({ mcpServers: { a: "oops", b: { args: "x" }, c: { url: "ftp://x" }, d: { env: [] , command: "x" }, e: {} } })
    expect(result.issues.length).toBe(5)
    expect(result.serversChecked).toBe(0)
  })
  it("caps the number of servers and says so", () => {
    const many = Object.fromEntries(Array.from({ length: MAX_SERVERS + 5 }, (_, i) => [`s${i}`, { command: "node" }]))
    const result = run({ mcpServers: many })
    expect(result.serversChecked).toBe(MAX_SERVERS)
    expect(result.issues[0].message).toMatch(/not assessed/)
  })
})

describe("input handling and malicious input", () => {
  it("rejects empty, non-object, and map-less input with an error", () => {
    for (const text of ["", "   ", "[]", "42", "{}", '{"mcpServers": []}']) {
      expect(checkConfig(text).ok).toBe(false)
    }
  })
  it("returns a parse error that does not contain the input", () => {
    const result = checkConfig(`{"mcpServers": {"a": "${CANARY}" `)
    expect(result.ok).toBe(false)
    expect(JSON.stringify(result)).not.toContain(CANARY)
  })
  it("rejects oversized input", () => {
    const result = checkConfig(" ".repeat(MAX_INPUT_BYTES + 1))
    expect(result).toMatchObject({ ok: false })
    expect((result as { error: string }).error).toMatch(/limit/)
  })
  it("rejects multi-byte input over the byte cap", () => {
    expect(checkConfig("é".repeat(MAX_INPUT_BYTES / 2 + 1)).ok).toBe(false)
  })
  it("survives deeply nested JSON", () => {
    expect(checkConfig("[".repeat(100000)).ok).toBe(false)
  })
  it("is not affected by prototype-pollution keys or prototype-named commands", () => {
    const text = `{"mcpServers": {"__proto__": {"command": "constructor", "args": ["-c","x"], "env": {"__proto__": "x"}}, "constructor": {"command": "toString"}}}`
    expect(() => checkConfig(text)).not.toThrow()
    expect(({} as Record<string, unknown>).polluted).toBeUndefined()
    expect(checkConfig(text).ok).toBe(true)
  })
  it("keeps markup in names inert and bounded", () => {
    const name = "<img src=x onerror=alert(1)>" + "A".repeat(500)
    const result = run({ mcpServers: { [name]: { command: "npx", args: ["pkg"] } } })
    expect(result.findings[0].server.length).toBeLessThanOrEqual(70)
  })
  it("masks control and bidi characters in labels", () => {
    const result = run({ mcpServers: { ["a‮b\nc"]: { command: "npx", args: ["pkg"] } } })
    expect(result.findings[0].server).toBe("a?b?c")
  })
  it("never evaluates input", () => {
    const g = globalThis as Record<string, unknown>
    g.__pwned = false
    checkConfig(`{"mcpServers":{"a":{"command":"node","args":["-e","globalThis.__pwned=true"]}}}`)
    expect(g.__pwned).toBe(false)
  })
})
