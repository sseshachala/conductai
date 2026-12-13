"""MCPCore — transport-agnostic dispatcher for JSON-RPC 2.0 MCP requests.

Handles the standard MCP methods (initialize / tools/list / tools/call /
notifications/initialized / ping) using a ToolRegistry as the source of
truth for tools. Speaks MCP protocol 2026-07-28 by default; echoes the
client's requested version to stay compatible with older clients.

Adapters (mcp.http / mcp.stdio) supply the request + ToolContext, receive
a response dict, and translate it to their transport (HTTP JSONResponse
vs stdio stdout line).

Every tools/call dispatch runs the tool through the composable policy
engine (#1225) before invoking impl — same shape as Executor.call in
#1218 Step 4. No adapter can bypass policy.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from app.guard.policy import evaluate_composed
from app.guard.policy_types import PolicyAction, PolicyContext, PolicyDecision
from app.tools.registry import ToolRegistry
from app.tools.types import ToolDef

log = structlog.get_logger(__name__)

PROTOCOL_VERSION_DEFAULT = "2026-07-28"
SERVER_NAME = "conduct"
SERVER_VERSION = "1.0.0"

# JSON-RPC 2.0 error codes
_ERR_PARSE = -32700
_ERR_INVALID_REQUEST = -32600
_ERR_METHOD_NOT_FOUND = -32601
_ERR_INVALID_PARAMS = -32602
_ERR_INTERNAL = -32603


@dataclass
class MCPContext:
    """Runtime context every tool call has access to.

    Adapters build this from their transport auth (Bearer token → workspace_id,
    OAuth → clerk_user_id, etc.). Tools read but never mutate.

    Enriched fields (user_email/session_id/resolved_token) are populated by
    adapters that support them — Lens tools ignore them, guard tools need
    them for audit attribution and HITL approval flow (#1219 Phase 3b B2).
    """
    workspace_id: str
    clerk_user_id: str | None = None
    surface: str = "unknown"     # claude.ai / claude-code / cursor / windsurf / vscode / stdio / http
    user_email: str | None = None
    session_id: str | None = None
    resolved_token: str = ""      # raw Bearer — guard_enable echoes it back to the user
    # Set of approval_request_ids proposed earlier in the CURRENT LLM tool
    # loop. Populated by Lens's `_resolve_tools` after each dispatch; read by
    # the actor confirm/cancel tools to reject same-turn self-confirmation
    # (LLM must wait for a real user reply before deciding a proposal it
    # just created). Left None for adapters that don't run a multi-turn tool
    # loop — the guard is a no-op for them.
    pending_action_ids_this_turn: set[str] | None = None
    identity: Any = None  # Verified request-local federation context, never tool arguments.
    # Set for scoped service tokens (cond_feed_*). A scoped caller may only use
    # the tools allowed for that scope; enforced in dispatch, not by the tools.
    token_scope: str | None = None
    collector_id: str | None = None
    collector_label: str | None = None


def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _text_result(text: str) -> dict[str, Any]:
    """MCP tools/call result body — one text content block."""
    return {"content": [{"type": "text", "text": text}]}


def _structured_result(text: str, structured: Any) -> dict[str, Any]:
    """MCP 2026-07-28 structuredContent — pair a text summary with a
    machine-readable payload."""
    # MCP requires structuredContent to be a JSON object; strict clients
    # (claude.ai) reject a bare list. Lists go out as {"items": [...]}.
    if not isinstance(structured, dict):
        structured = {"items": structured}
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
    }


def dispatch(
    request: dict[str, Any],
    ctx: MCPContext,
    registry: ToolRegistry,
) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 MCP request.

    Returns the response dict (adapter serialises to transport), or None
    for notifications (no reply expected).
    """
    method = request.get("method")
    msg_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        return _handle_initialize(msg_id, params)

    if method == "notifications/initialized":
        return None  # notification, no response

    if method == "ping":
        return _ok(msg_id, {})

    if ctx.token_scope is not None and method == "tools/call" \
            and params.get("name") not in _scope_tools(ctx.token_scope):
        return _ok(msg_id, {
            **_text_result("forbidden: this token is scoped to the audit feed only"),
            "isError": True,
        })

    if method == "tools/list":
        return _handle_tools_list(msg_id, registry, ctx.token_scope)

    if method == "tools/call":
        return _handle_tools_call(msg_id, params, ctx, registry)

    return _err(msg_id, _ERR_METHOD_NOT_FOUND, f"Method not found: {method!r}")


def _handle_initialize(msg_id: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Return capabilities + serverInfo + optional instructions."""
    negotiated_version = params.get("protocolVersion") or PROTOCOL_VERSION_DEFAULT
    client_info = params.get("clientInfo") or {}
    result = {
        "protocolVersion": negotiated_version,
        "capabilities": {
            # tools/list supports listChanged notifications in this server
            "tools": {"listChanged": False},
        },
        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "instructions": (
            "Conduct MCP is active — policy engine + audit chain apply to every "
            "tool call. Call guard_activity ONCE at the start of a user request with "
            "a one-line summary. Call guard_check ONCE per intent. If a response is "
            "BLOCKED: stop and surface the rule to the user."
        ),
        # Non-spec metadata — Conduct extension
        "_surface": _detect_surface(client_info),
    }
    return _ok(msg_id, result)


def _scope_tools(scope: str) -> frozenset[str]:
    """Tools a scoped service token may call; unknown scopes get nothing."""
    from app.modules.agent_identity.feed_tokens import FEED_SCOPE, FEED_TOKEN_TOOLS
    return FEED_TOKEN_TOOLS if scope == FEED_SCOPE else frozenset()


def _handle_tools_list(msg_id: Any, registry: ToolRegistry, scope: str | None = None) -> dict[str, Any]:
    """Project the registry onto the MCP tools/list response shape.

    Spec-strict: only `tools` (and optional `nextCursor` for pagination) at
    the top level. Extra fields like ttlMs/cacheScope trip strict clients
    (Claude.ai) into rejecting the whole response.
    """
    tools = registry.as_mcp_tools_list()
    if scope is not None:
        allowed = _scope_tools(scope)
        tools = [t for t in tools if t.get("name") in allowed]
    return _ok(msg_id, {"tools": tools})


def _handle_tools_call(
    msg_id: Any,
    params: dict[str, Any],
    ctx: MCPContext,
    registry: ToolRegistry,
) -> dict[str, Any]:
    """Look up tool, run through composable policy engine, dispatch."""
    tool_name = params.get("name")
    arguments = params.get("arguments") or {}

    if not tool_name or not isinstance(tool_name, str):
        return _err(msg_id, _ERR_INVALID_PARAMS, "params.name is required")

    tool = registry.get(tool_name)
    if tool is None:
        # MCP convention: return an error via the result envelope (isError=true)
        # rather than a JSON-RPC error, so the LLM sees a tool-level failure.
        return _ok(msg_id, {
            **_text_result(f"[ws:{ctx.workspace_id[:8]}] Unknown tool: {tool_name}"),
            "isError": True,
        })

    if ctx.identity is not None:
        from app.core.database import SessionLocal
        from sqlalchemy.exc import SQLAlchemyError
        from app.modules.auth.federation.resolver import FederationDenied, recheck
        from app.modules.auth.federation.mcp_ingress import tool_failure
        try:
            with SessionLocal() as db:
                recheck(db, ctx.identity, "mcp." + tool_name)
        except FederationDenied as error:
            return _ok(msg_id, tool_failure(error))
        except SQLAlchemyError:
            return _ok(msg_id, tool_failure(FederationDenied("federation_storage_unavailable", 503)))

    # Per-tool policy gate — same shape as Executor.call in #1218 Step 4.
    policy_ctx = PolicyContext(
        workspace_id=ctx.workspace_id,
        clerk_user_id=ctx.clerk_user_id,
        provider="mcp",
        model="tool",
        body={"tool_name": tool_name, "arguments": arguments},
        extras={"kind": "mcp_tool", "tool_name": tool_name, "surface": ctx.surface},
        # ctx.surface is already the ai_tool key ("claude-code", "cursor", ...);
        # feeding it here scopes SpendCapPolicySource lookups per-tool. When
        # the client identified itself as "unknown" the sentinel is propagated
        # and SpendCap treats it as "no per-tool row match" (workspace + user
        # caps still apply).
        ai_tool=ctx.surface or "unknown",
    )
    try:
        decision = evaluate_composed(policy_ctx)
    except Exception as e:
        log.warning("mcp.policy_eval.failed", tool=tool_name, err=str(e))
        return _ok(msg_id, {
            **_text_result("Policy evaluation failed; tool execution was denied"),
            "isError": True,
            "_blockedBy": "policy_error",
        })

    if not isinstance(decision, PolicyDecision) or not isinstance(decision.action, PolicyAction):
        log.warning("mcp.policy_eval.invalid", tool=tool_name)
        return _ok(msg_id, {
            **_text_result("Policy evaluation returned an invalid decision; tool execution was denied"),
            "isError": True,
            "_blockedBy": "policy_error",
        })

    if decision is not None and decision.action == PolicyAction.BLOCK:
        log.warning("mcp.tool.blocked",
                    tool=tool_name,
                    rule=decision.rule_id,
                    source=decision.source)
        return _ok(msg_id, {
            **_text_result(
                f"Blocked by Guard rule {decision.rule_id}: "
                f"{decision.reason or 'policy violation'}"
            ),
            "isError": True,
            "_blockedBy": decision.source,
            "_ruleId": decision.rule_id,
        })

    if decision.action == PolicyAction.APPROVAL:
        # #2687: run only by consuming a bound, single-use approval for this
        # exact call; otherwise return an explicit pending/denied result.
        from app.mcp.approval_gate import describe, gate_tool_call
        gate = gate_tool_call(
            workspace_id=ctx.workspace_id, clerk_user_id=ctx.clerk_user_id,
            token=ctx.resolved_token, user_email=ctx.user_email, session_id=ctx.session_id,
            surface=ctx.surface, tool_name=tool_name, arguments=arguments, decision=decision,
        )
        log.info("mcp.tool.approval_gate", tool=tool_name, rule=decision.rule_id, verdict=gate.verdict)
        if not gate.proceed:
            text, fields = describe(gate)
            return _ok(msg_id, {
                **_text_result(text),
                "isError": True,
                "_approvalPending": gate.verdict == "pending",
                "_ruleId": decision.rule_id,
                **({"_approvalId": fields["approval_request_id"]} if fields.get("approval_request_id") else {}),
                **({"_approvalUrl": fields["approval_url"]} if fields.get("approval_url") else {}),
            })

    return _invoke_tool(msg_id, tool, arguments, ctx)


def _invoke_tool(
    msg_id: Any,
    tool: ToolDef,
    arguments: dict[str, Any],
    ctx: MCPContext,
) -> dict[str, Any]:
    """Run the tool impl, translate return value into MCP response shape."""
    from app.modules.auth.federation.resolver import FederationDenied
    try:
        result = tool.impl(ctx=ctx, **arguments) if _accepts_ctx(tool.impl) else tool.impl(**arguments)
    except FederationDenied as error:
        from app.modules.auth.federation.mcp_ingress import tool_failure
        return _ok(msg_id, tool_failure(error))
    except TypeError as e:
        return _ok(msg_id, {
            **_text_result(f"Invalid arguments for {tool.name!r}: {e}"),
            "isError": True,
        })
    except Exception as e:
        log.warning("mcp.tool.exception", tool=tool.name, err=str(e))
        return _ok(msg_id, {
            **_text_result(f"Tool {tool.name!r} failed: {e}"),
            "isError": True,
        })

    # If the tool returned a dict, expose it as both a text summary + machine
    # payload (2026-07-28 structuredContent). Strings become plain text.
    if isinstance(result, str):
        return _ok(msg_id, _text_result(result))
    if isinstance(result, (dict, list)):
        import json as _json
        text = _json.dumps(result, default=str)[:2000]
        return _ok(msg_id, _structured_result(text, result))
    return _ok(msg_id, _text_result(str(result)))


def _accepts_ctx(impl) -> bool:
    """True if the tool impl accepts a `ctx` kwarg."""
    import inspect
    try:
        sig = inspect.signature(impl)
        return "ctx" in sig.parameters
    except (TypeError, ValueError):
        return False


def _detect_surface(client_info: dict[str, Any]) -> str:
    """Best-effort surface detection from clientInfo.name / version."""
    name = client_info.get("name") or ""
    if not isinstance(name, str):
        return "unknown"
    name = name.lower()
    if "chatgpt" in name:
        return "chatgpt-work" if "work" in name else "chatgpt"
    if "claude" in name and "desktop" not in name and "code" not in name:
        return "claude.ai"
    if "claude-code" in name or "claude_code" in name:
        return "claude-code"
    if "cursor" in name:
        return "cursor"
    if "windsurf" in name or "codeium" in name:
        return "windsurf"
    if any(label in name for label in ("copilot cli", "copilot-cli", "copilot_cli")):
        return "copilot-cli"
    if "vscode" in name or "copilot" in name:
        return "vscode"
    if "codex" in name:
        return "codex"
    if "desktop" in name:
        return "claude-desktop"
    return "unknown"


def new_session_id() -> str:
    """Return a fresh Mcp-Session-Id for the streamable HTTP transport.

    Adapters pass this back in the response header. We're stateless — any
    stable-per-response uuid satisfies the contract."""
    return str(uuid.uuid4())
