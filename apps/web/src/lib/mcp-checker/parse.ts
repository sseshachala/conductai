import { MAX_INPUT_BYTES, SERVER_MAP_PATHS } from "./constants"
import { isRecord } from "./text"

export type ParseResult =
  | { ok: true; servers: [string, unknown][]; mapPath: string }
  | { ok: false; error: string }

/** Remove // and block comments and trailing commas outside strings (VS Code JSONC). */
export function stripJsonc(text: string): string {
  let out = ""
  let i = 0
  let inString = false
  while (i < text.length) {
    const ch = text[i]
    const next = text[i + 1]
    if (inString) {
      out += ch
      if (ch === "\\") {
        out += next ?? ""
        i += 2
        continue
      }
      if (ch === '"') inString = false
      i += 1
    } else if (ch === '"') {
      inString = true
      out += ch
      i += 1
    } else if (ch === "/" && next === "/") {
      while (i < text.length && text[i] !== "\n") i += 1
    } else if (ch === "/" && next === "*") {
      const end = text.indexOf("*/", i + 2)
      i = end === -1 ? text.length : end + 2
    } else {
      out += ch
      i += 1
    }
  }
  return removeTrailingCommas(out)
}

function removeTrailingCommas(text: string): string {
  let out = ""
  let inString = false
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]
    if (inString) {
      out += ch
      if (ch === "\\") {
        out += text[i + 1] ?? ""
        i += 1
      } else if (ch === '"') inString = false
      continue
    }
    if (ch === '"') inString = true
    if (ch === ",") {
      let j = i + 1
      while (j < text.length && /\s/.test(text[j])) j += 1
      if (text[j] === "}" || text[j] === "]") continue
    }
    out += ch
  }
  return out
}

function byteLength(text: string): number {
  // Cheap upper bound first, so a huge paste is rejected before encoding it.
  if (text.length > MAX_INPUT_BYTES) return text.length
  return new TextEncoder().encode(text).length
}

function lookup(root: Record<string, unknown>, path: readonly string[]): unknown {
  let node: unknown = root
  for (const key of path) {
    if (!isRecord(node) || !Object.prototype.hasOwnProperty.call(node, key)) return undefined
    node = node[key]
  }
  return node
}

/**
 * Parse pasted text and locate the MCP server map. Supports mcpServers (Claude Desktop,
 * Claude Code, Cursor, Windsurf), servers (VS Code mcp.json) and mcp.servers (VS Code
 * settings.json). Parse errors never include the input text.
 */
export function parseConfig(text: string): ParseResult {
  if (byteLength(text) > MAX_INPUT_BYTES) {
    return {
      ok: false,
      error: `That input is larger than the ${MAX_INPUT_BYTES / 1024} KiB limit. Paste only the MCP servers section, or use the local scanner.`,
    }
  }
  if (text.trim() === "") return { ok: false, error: "Paste an MCP configuration to check." }
  let doc: unknown
  try {
    doc = JSON.parse(text)
  } catch {
    try {
      doc = JSON.parse(stripJsonc(text))
    } catch (error) {
      const detail = error instanceof SyntaxError ? "it is not valid JSON" : "it could not be read"
      return { ok: false, error: `The configuration could not be checked because ${detail}. Fix the syntax and try again.` }
    }
  }
  if (!isRecord(doc)) {
    return { ok: false, error: "Expected a JSON object containing an MCP server map such as mcpServers." }
  }
  for (const path of SERVER_MAP_PATHS) {
    const found = lookup(doc, path)
    if (found === undefined) continue
    if (!isRecord(found)) {
      return { ok: false, error: `${path.join(".")} must be an object that maps server names to settings.` }
    }
    return { ok: true, servers: Object.entries(found), mapPath: path.join(".") }
  }
  return {
    ok: false,
    error:
      "No MCP server map found. Expected a top-level mcpServers, servers or mcp.servers object. Nothing was checked, which is not the same as no findings.",
  }
}
