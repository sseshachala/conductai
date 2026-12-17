"""What each Guard enforcement surface can do today (#2686).

``pep_registry.PEP_CAPABILITIES`` says which gates each enforcement-point
type (hook, proxy, MCP, runtime) evaluates. This module goes one level down:
one entry per concrete surface a customer installs, with what it does before
a call, on the reply, on a stream, on an approval, on an engine error, when
Guard is unreachable and under the workspace's advisory mode. Each claim names
the code that backs it. ``known_gaps`` lists behaviour that is weaker than a
reader would assume, so unsupported interception stays explicit.

The generated coverage document renders this table, and
``tests/guard/test_surface_capabilities.py`` ties the key claims to code.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.modules.guard import surface_capability_constants as C
from app.modules.guard.pep_registry import PEP_CAPABILITIES


@dataclass(frozen=True)
class Capability:
    mode: str
    evidence: str


@dataclass(frozen=True)
class SurfaceDeclaration:
    id: str
    label: str
    pep: str                 # key in PEP_CAPABILITIES
    gates: frozenset[str]    # subset of PEP_CAPABILITIES[pep]
    entry_point: str
    capabilities: dict[str, Capability]
    known_gaps: tuple[str, ...] = ()
    acceptance: str = C.ACCEPTANCE_PENDING
    # What a real install proved: client and conduct-cli versions, platform, date,
    # what was exercised and where the evidence lives. Required unless pending.
    acceptance_evidence: str = ""
    catalog_id: str | None = None  # id in config/tool_catalog.json, if any


def _caps(**fields: tuple[str, str]) -> dict[str, Capability]:
    return {name: Capability(*fields[name]) for name in C.CAPABILITY_FIELDS}


_HOOK_FAIL_MODE = (
    C.FOLLOWS_FAIL_MODE,
    "No cached policy, or a policy that is unreadable or fails its signature "
    "check, blocks under fail_closed (pretooluse.main, check_policy).",
)
_HOOK_ENGINE_ERROR = (
    C.FOLLOWS_FAIL_MODE,
    "An unreadable or wrongly signed policy, unparseable hook input, conduct-cli "
    "missing for the hook's Python, or an unexpected hook error follows fail_mode "
    "(check_policy, pretooluse.main, guard_commands/hooks.py launcher).",
)
_HOOK_GAPS = (
    "A failed background policy sync keeps the stale cached policy without "
    "warning (pretooluse._maybe_sync_policy).",
)
_EDITOR_GAPS = (
    "Post-call hooks record the call; they do not scan tool output.",
    "A missing workspace or cached policy denies regardless of fail_mode "
    "(hooks/editors.run).",
)

SURFACES: tuple[SurfaceDeclaration, ...] = (
    SurfaceDeclaration(
        id="claude-code", label="Claude Code hook", pep="hook", gates=frozenset({"action"}),
        catalog_id="claude-code",
        entry_point="PreToolUse/PostToolUse hooks (packages/conduct-cli hooks/pretooluse.py, posttooluse.py)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "Every tool call (matcher .*) is checked against the cached, "
                      "signed policy when the hook is installed and synced; block exits 2."),
            response=(C.NEXT_CALL, "Tool output is scanned after the call; a block hit denies the "
                      "next call once (posttooluse._scan_tool_output)."),
            streaming=(C.NOT_SUPPORTED, "Hooks see whole tool calls, not model streams."),
            approval=(C.WAITS, "Waits up to 240 s (SURFACE_CLIENT_WAIT_SEC); hook timeout 300 s."),
            observation=(C.OBSERVED, "PostToolUse records status, tokens and cost."),
            on_error=_HOOK_ENGINE_ERROR,
            offline=_HOOK_FAIL_MODE,
            advisory_mode=(C.HONORED, "Matches are recorded as audited and allowed."),
        ),
        known_gaps=_HOOK_GAPS,
        acceptance=C.ACCEPTANCE_VERIFIED,
        acceptance_evidence=(
            "Claude Code 2.1.351 with conduct-cli 0.21.x hooks on macOS, 2026-12-10 to 2026-12-17 "
            "(production audit log): pre-call blocks on Bash, Write and Agent tool calls "
            "(no-rm-rf, no-env-read, no_model_extract, no_privilege_escalat and others) each "
            "returned a receipt, and approve-prod-deploy held a Bash call as pending until an "
            "admin approved it in the console, after which the retried call ran."
        ),
    ),
    SurfaceDeclaration(
        id="codex", label="Codex hook", pep="hook", gates=frozenset({"action"}),
        catalog_id="codex",
        entry_point="Codex PreToolUse/PostToolUse hooks (same script as Claude Code)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "Same policy check as Claude Code for the tool calls Codex "
                      "sends to hooks."),
            response=(C.NEXT_CALL, "Same output scan as Claude Code; the token policy check is skipped."),
            streaming=(C.NOT_SUPPORTED, "Hooks see whole tool calls, not model streams."),
            approval=(C.WAITS, "Waits up to 240 s when the surface is detected as Codex; otherwise "
                      "denies until approved."),
            observation=(C.OBSERVED, "PostToolUse records status and output events."),
            on_error=_HOOK_ENGINE_ERROR,
            offline=_HOOK_FAIL_MODE,
            advisory_mode=(C.HONORED, "Same as Claude Code."),
        ),
        known_gaps=_HOOK_GAPS + (
            "Which Codex tool kinds reach hooks is not verified on a live install.",
        ),
        acceptance=C.ACCEPTANCE_PARTIAL,
        acceptance_evidence=(
            "Hook level only, 2026-12-17: `conduct guard tool verify` (conduct-cli 0.21.3, macOS, "
            "codex-cli 0.176.0) ran the installed Codex PreToolUse hook, which allowed a harmless read "
            "and blocked the canary (conduct-verify-canary) for installation 3e83f2f12daa under policy "
            "hash v6-6bf0d346e4475f91. A full `codex exec` session is not accepted yet: that install "
            "routes models through the gateway's OpenAI route, whose upstream key returns 429."
        ),
    ),
    SurfaceDeclaration(
        id="copilot-cli", label="Copilot CLI hook", pep="hook", gates=frozenset({"action"}),
        catalog_id="copilot-cli",
        entry_point="preToolUse/postToolUse hooks (hooks/copilot.py)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "Runs the shared policy check in a subprocess (20 s); tool "
                      "names are normalized."),
            response=(C.NOT_SUPPORTED, "Post hooks record an audited event; no output scan."),
            streaming=(C.NOT_SUPPORTED, "Hooks see whole tool calls, not model streams."),
            approval=(C.DENY_UNTIL_APPROVED, "No wait; denies with the approval-pending message."),
            observation=(C.OBSERVED, "postToolUse and failure events are recorded."),
            on_error=(C.FAIL_CLOSED, "Subprocess timeout, OS error or a bad payload denies "
                      "(hooks/copilot.py); policy problems follow fail_mode."),
            offline=_HOOK_FAIL_MODE,
            advisory_mode=(C.HONORED, "Through the shared policy check."),
        ),
        acceptance=C.ACCEPTANCE_VERIFIED,
        acceptance_evidence=(
            "Copilot CLI with conduct-cli 0.21.3 hooks on macOS, 2026-12-17: in a real `copilot -p` "
            "agent session the model chose a shell `cat` of the verification canary path and the "
            "installed preToolUse hook denied it (conduct-verify-canary; production audit event "
            "blocked, ai_tool copilot-cli). `conduct guard tool verify` also recorded the "
            "allow/block pair for installation 01274f812658 (policy hash v6-6bf0d346e4475f91)."
        ),
    ),
    SurfaceDeclaration(
        id="cursor", label="Cursor hook", pep="hook", gates=frozenset({"action"}),
        catalog_id="cursor",
        entry_point="preToolUse/postToolUse/postToolUseFailure hooks (hooks/editors.py)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "Denies with permission: deny. Shell, Read, Write and Delete "
                      "are mapped; other tool names are checked as Cursor names them."),
            response=(C.NOT_SUPPORTED, "Post hooks record only."),
            streaming=(C.NOT_SUPPORTED, "Hooks see whole tool calls, not model streams."),
            approval=(C.DENY_UNTIL_APPROVED, "No wait; denies with the reason."),
            observation=(C.OBSERVED, "Post and failure hooks are recorded."),
            on_error=(C.FAIL_CLOSED, "Hook installed with failClosed and a 25 s timeout; "
                      "subprocess errors deny."),
            offline=(C.FAIL_CLOSED, "No workspace or no cached policy denies."),
            advisory_mode=(C.HONORED, "Through the shared policy check."),
        ),
        known_gaps=_EDITOR_GAPS + (
            "No beforeShellExecution, beforeMCPExecution or beforeReadFile hooks are installed.",
        ),
    ),
    SurfaceDeclaration(
        id="windsurf", label="Windsurf hook", pep="hook", gates=frozenset({"action"}),
        catalog_id="windsurf",
        entry_point="pre_/post_ read_code, write_code, run_command, mcp_tool_use hooks (hooks/editors.py)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "File reads and writes, commands and MCP tool use; block exits 2."),
            response=(C.NOT_SUPPORTED, "Post hooks record only."),
            streaming=(C.NOT_SUPPORTED, "Hooks see whole tool calls, not model streams."),
            approval=(C.DENY_UNTIL_APPROVED, "No wait; denies."),
            observation=(C.OBSERVED, "Post hooks are recorded."),
            on_error=(C.FAIL_CLOSED, "Subprocess errors deny."),
            offline=(C.FAIL_CLOSED, "No workspace or no cached policy denies."),
            advisory_mode=(C.HONORED, "Through the shared policy check."),
        ),
        known_gaps=_EDITOR_GAPS + ("No hook timeout is written for Windsurf.",),
    ),
    SurfaceDeclaration(
        id="gateway", label="Conduct Gateway (Anthropic Messages, OpenAI Chat, Responses)",
        pep="proxy", gates=frozenset({"prompt", "response"}),
        entry_point="/gateway/v1/{anthropic,openai} (modules/guard/gateway_handler.py)",
        capabilities=_caps(
            pre_call=(C.ENFORCED, "Prompt gate on every routed request; block returns 403 "
                      "(gateway_phase_policy)."),
            response=(C.ENFORCED, "Non-streaming replies: tool-argument check (502) and response "
                      "gate (451) before return; an approval verdict withholds the reply "
                      "(gateway_helpers._apply_response_gate)."),
            streaming=(C.ENFORCED, "Streamed tool calls are held and checked "
                       "(guard_gateway_tools_stream_enabled, default on). Streamed text is held "
                       "and checked when the workspace has response rules that can block; "
                       "otherwise it streams unchanged (gateway_stream_hold)."),
            approval=(C.DENY_UNTIL_APPROVED, "Returns 428 guard_approval_required; a bound, "
                      "approved retry proceeds once."),
            observation=(C.OBSERVED, "Every request is recorded with usage and decision."),
            on_error=(C.FOLLOWS_DENY_ON_ERROR, "Policy load, response-gate and held-stream check "
                      "errors follow deny_on_error (default on); streamed tool-policy errors "
                      "always deny."),
            offline=(C.NOT_APPLICABLE, "The gateway is part of Guard."),
            advisory_mode=(C.HONORED, "Block and approval rule hits are recorded as warnings "
                           "(app/guard/policy.evaluate); caps and engine errors still block."),
        ),
        known_gaps=(
            "Setting GUARD_GATEWAY_TOOLS_STREAM_ENABLED=false turns off streamed tool-call "
            "checks on routes without a v2 plan.",
            "A held reply is delivered all at once after the check, not token by token.",
        ),
        acceptance=C.ACCEPTANCE_PARTIAL,
        acceptance_evidence=(
            "Anthropic Messages accepted 2026-12-16 with Claude Code 2.1.351 (`claude -p`, "
            "streaming) through gateway.conductai.ai: the prompt gate blocked a credential "
            "(proxy-no-credential-leak, 403 with receipt) and a temporary response-gate rule "
            "withheld a streamed reply (451 with the rule message; an ordinary reply was "
            "delivered). Evidence: #2686 live-check comment. OpenAI Chat and Responses are not "
            "accepted yet: the upstream OpenAI key returns 429 (quota)."
        ),
    ),
    SurfaceDeclaration(
        id="mcp", label="Conduct MCP guard_check", pep="mcp", gates=frozenset({"action"}),
        entry_point="MCP tools guard_check / guard_check_prompt (modules/guard/mcp_impls.py)",
        capabilities=_caps(
            pre_call=(C.ADVISORY, "Returns a verdict string; the agent must call it and obey it."),
            response=(C.NOT_SUPPORTED, "Not applicable to an agent-invoked check."),
            streaming=(C.NOT_SUPPORTED, "Not applicable to an agent-invoked check."),
            approval=(C.DENY_UNTIL_APPROVED, "Returns PENDING approval; no wait."),
            observation=(C.OBSERVED, "Each check is recorded."),
            on_error=(C.FOLLOWS_DENY_ON_ERROR, "Rule-load errors return BLOCKED, or an advisory "
                      "fail-open string when deny_on_error is off; missing config blocks."),
            offline=(C.NOT_APPLICABLE, "The MCP server is part of Guard."),
            advisory_mode=(C.HONORED, "Matches are returned as advisory."),
        ),
        known_gaps=("Protection depends entirely on the agent calling guard_check first.",),
    ),
    SurfaceDeclaration(
        id="workflow-runtime", label="Workflow runtime", pep="runtime", gates=frozenset({"action"}),
        entry_point="Workflow block boundary and brain/agentic tool calls (apps/api/app/runtime)",
        capabilities=_caps(
            pre_call=(C.ENFORCED, "Workflow state is checked before brain, tool and output blocks; "
                      "each brain tool call is checked before dispatch (blocks/brain_tools.py)."),
            response=(C.NOT_SUPPORTED, "Model replies inside a block are not policy-checked here; "
                      "LLM calls route through the gateway."),
            streaming=(C.NOT_SUPPORTED, "Not applicable."),
            approval=(C.PAUSES_RUN, "Block-level approval pauses the run; a per-tool approval "
                      "returns [approval_pending] to the model instead of pausing."),
            observation=(C.OBSERVED, "Run events record each decision."),
            on_error=(C.FOLLOWS_DENY_ON_ERROR, "Policy load and per-tool check errors follow "
                      "deny_on_error (blocks/brain_tools.py)."),
            offline=(C.NOT_APPLICABLE, "Runs inside Conduct."),
            advisory_mode=(C.HONORED, "Block-level scan only."),
        ),
        known_gaps=(
            "Per-tool checks ignore advisory_mode.",
        ),
    ),
    SurfaceDeclaration(
        id="agent-sdk", label="Agent SDK adapters (conduct-agent-guard)",
        pep="mcp", gates=frozenset({"action"}),
        entry_point="Pre-tool adapters for Claude Agent SDK, OpenAI Agents SDK, LangChain, CrewAI, "
                    "Google ADK (packages/conduct-agent-guard)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "Wrapped tools call guard_check before running; OpenAI "
                      "Agents SDK covers function tools only."),
            response=(C.NOT_SUPPORTED, "No reply or tool-output check."),
            streaming=(C.NOT_SUPPORTED, "No stream check."),
            approval=(C.TREATED_AS_DENY, "An approval verdict blocks the tool call."),
            observation=(C.OBSERVED, "Each check is recorded by guard_check."),
            on_error=(C.FOLLOWS_DENY_ON_ERROR, "Server-side errors follow deny_on_error."),
            offline=(C.FAIL_CLOSED, "Unreachable Guard denies by default (unreachable_fallback)."),
            advisory_mode=(C.HONORED, "Advisory verdicts are allowed; an unrecognized reply "
                           "blocks under fail_closed."),
        ),
    ),
    SurfaceDeclaration(
        id="litellm", label="LiteLLM guardrail (conduct-litellm-guard)",
        pep="proxy", gates=frozenset({"prompt"}),
        entry_point="LiteLLM pre_call / pre_mcp_call guardrail (packages/conduct-litellm-guard)",
        capabilities=_caps(
            pre_call=(C.CONDITIONAL, "Prompt gate via guard_check_prompt when the guardrail is "
                      "configured in LiteLLM; block and approval raise."),
            response=(C.NOT_SUPPORTED, "post_call only logs correlation ids."),
            streaming=(C.NOT_SUPPORTED, "No stream check."),
            approval=(C.TREATED_AS_DENY, "PENDING approval is treated as a block."),
            observation=(C.OBSERVED, "Each check is recorded by guard_check_prompt."),
            on_error=(C.FOLLOWS_DENY_ON_ERROR, "Server-side errors follow deny_on_error."),
            offline=(C.FAIL_CLOSED, "Unreachable Guard denies by default."),
            advisory_mode=(C.HONORED, "Advisory verdicts are allowed."),
        ),
    ),
)

_BY_ID = {s.id: s for s in SURFACES}


def surface(surface_id: str) -> SurfaceDeclaration:
    return _BY_ID[surface_id]


def validate(declarations: tuple[SurfaceDeclaration, ...] = SURFACES) -> None:
    """Raise ValueError if a declaration breaks the contract."""
    seen: set[str] = set()
    for decl in declarations:
        if decl.id in seen:
            raise ValueError(f"duplicate surface {decl.id}")
        seen.add(decl.id)
        if decl.pep not in PEP_CAPABILITIES:
            raise ValueError(f"{decl.id}: unknown pep {decl.pep}")
        if not decl.gates or not decl.gates <= PEP_CAPABILITIES[decl.pep]:
            raise ValueError(f"{decl.id}: gates {sorted(decl.gates)} not provided by {decl.pep}")
        if set(decl.capabilities) != set(C.CAPABILITY_FIELDS):
            raise ValueError(f"{decl.id}: capabilities must declare {C.CAPABILITY_FIELDS}")
        for name, cap in decl.capabilities.items():
            if cap.mode not in C.CAPABILITY_MODES[name]:
                raise ValueError(f"{decl.id}.{name}: mode {cap.mode!r} not allowed")
            if not cap.evidence.strip():
                raise ValueError(f"{decl.id}.{name}: evidence is required")
        if decl.acceptance not in C.ACCEPTANCE_STATES:
            raise ValueError(f"{decl.id}: acceptance {decl.acceptance!r}")
        if decl.acceptance != C.ACCEPTANCE_PENDING and not decl.acceptance_evidence.strip():
            raise ValueError(f"{decl.id}: acceptance {decl.acceptance!r} needs acceptance_evidence")
        if decl.acceptance == C.ACCEPTANCE_PENDING and decl.acceptance_evidence.strip():
            raise ValueError(f"{decl.id}: pending acceptance must not carry acceptance_evidence")


validate()
