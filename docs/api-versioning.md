# API versioning

## Scope

This document defines versioning strategy for Conduct enforcement APIs:

- Gateway surface (`/gateway/v1/{provider}/...`; legacy `/proxy/{provider}/...` still accepted).
- MCP guard surface (`/guard/mcp`, including `guard_check`).

## Versioning strategy

## 1) Proxy endpoints

- Gateway uses path-based versioning aligned with provider-compatible endpoint families.
- Current examples include:
  - `/gateway/v1/anthropic/v1/messages`
  - `/gateway/v1/openai/v1/chat/completions`
  - `/gateway/v1/perplexity/chat/completions`
- New breaking contracts must introduce a new explicit versioned path segment (for example `/gateway/v2/...`) rather than in-place breaking changes.
- Legacy `/proxy/{provider}/...` routes still work for backward compatibility but new integrations should target `/gateway/v1/`.

## 2) MCP guard endpoint

- Transport endpoint remains `/guard/mcp`.
- Protocol compatibility is declared via MCP protocol metadata (current value in code: `2024-11-05`).
- Tool contract changes to `guard_check` should remain backward compatible within the same protocol window.

## Backward compatibility guarantees

- Non-breaking additive changes (new optional fields, new metadata fields, new optional tool arguments) may ship in minor releases.
- Breaking changes require:
  1. version bump (path and/or protocol-level),
  2. migration notes,
  3. overlap period where old version remains available.

## Deprecation policy

- Minimum deprecation notice: **90 days** for production-facing API contract breaks.
- Deprecation communications should include:
  - affected endpoint/tool fields,
  - replacement contract,
  - exact removal date,
  - migration examples.

## Error model and negotiation notes

- Clients must treat unknown response fields as forward-compatible.
- Clients should branch on explicit action/decision semantics (`allow`, `warn`, `block`, `require_approval`) rather than brittle string matching on prose.
- Proxy callers should expect standard HTTP status handling plus provider passthrough failures.
- MCP callers should treat protocol mismatch as non-retryable until client/server protocol versions are aligned.

## OpenAPI publication guidance

- Publish source OpenAPI schema from FastAPI app in `apps/api/`.
- Recommended artifact location for generated specs:
  - `docs/reference/openapi/` (JSON and/or YAML), versioned by release tag.
- Release process guidance:
  1. generate schema from the tagged API build (for example `app.openapi()` from the tagged build, or `/openapi.json` on a local or `API_DOCS_ENABLED=true` instance),
  2. commit artifact under release-specific filename,
  3. link artifact in release notes.
- Keep MCP tool schema snapshots in the same release artifact set when exported by the release pipeline.
