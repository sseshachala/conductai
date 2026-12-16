"""What the hook does with a local policy it cannot trust (#2686).

A policy file that cannot be read, or whose signature does not match the
workspace signing key, follows the workspace fail mode: fail_closed (the
default) blocks the tool call; fail_open allows it and reports the problem.
Before #2686 both cases always allowed every tool call.
"""
from __future__ import annotations

RULE_ID = "policy-integrity"
REASON_UNREADABLE = "unreadable"
REASON_SIGNATURE = "signature mismatch"

BLOCK_MESSAGE = (
    "[ConductGuard] Local policy failed its integrity check ({reason}) — tool call "
    "blocked (fail-closed). Run `conduct guard sync` to refresh it. If this "
    "keeps happening, the signing key on this machine may be out of date: "
    "ask your admin for the current key."
)

# Hook input that is not valid JSON (#2686).
MALFORMED_INPUT_MESSAGE = (
    "[ConductGuard] Could not read the tool call sent to the hook - tool call "
    "blocked (fail-closed). Update your AI tool and run `conduct guard sync`."
)
