"""Deterministic credential redaction for the gateway prompt path.

A rule with ``redact: true`` (and action block/approval) does not refuse the
request. Every match of its ``match_pattern`` in the outgoing body is replaced
with ``[REDACTED:<kind>]`` and the request is forwarded. Output depends only on
the input text, so a replayed history redacts identically on every request and
provider prompt caching stays stable. Only counts per kind are reported, never
the matched text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.guard import redaction_constants as C

log = structlog.get_logger(__name__)


def is_redact_rule(rule: dict) -> bool:
    """True when the rule redacts instead of blocking."""
    return (
        rule.get(C.REDACT_RULE_FLAG) is True
        and (rule.get("action") or "").lower() in C.REDACT_ACTIONS
        and bool(rule.get("match_pattern"))
    )


def classify_kind(matched_text: str) -> str:
    for kind, pattern in C.KIND_CLASSIFIERS:
        if pattern.search(matched_text):
            return kind
    return C.FALLBACK_KIND


@dataclass
class RedactionResult:
    body: Any
    # {rule_id: {kind: count}}; contains counts only.
    counts: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(n for kinds in self.counts.values() for n in kinds.values())

    @property
    def rule_ids(self) -> list[str]:
        return sorted(self.counts)


def _redact_text(text: str, compiled: list[tuple[str, "re.Pattern[str]"]],
                 counts: dict[str, dict[str, int]]) -> str:
    for rule_id, pattern in compiled:
        def _sub(match: "re.Match[str]", _rid=rule_id) -> str:
            kind = classify_kind(match.group(0))
            bucket = counts.setdefault(_rid, {})
            bucket[kind] = bucket.get(kind, 0) + 1
            return C.PLACEHOLDER_TEMPLATE.format(kind=kind)
        text = pattern.sub(_sub, text)
    return text


def _walk(node: Any, compiled, counts, depth: int = 0) -> Any:
    """Return ``node`` with matches redacted; untouched subtrees are shared."""
    if depth > C.MAX_WALK_DEPTH:
        return node
    if isinstance(node, str):
        return _redact_text(node, compiled, counts)
    if isinstance(node, list):
        items = [_walk(v, compiled, counts, depth + 1) for v in node]
        return items if any(a is not b for a, b in zip(items, node)) else node
    if isinstance(node, dict):
        out, changed = {}, False
        for key, value in node.items():
            new = value if key in C.REDACT_SKIP_KEYS else _walk(value, compiled, counts, depth + 1)
            changed = changed or new is not value
            out[key] = new
        return out if changed else node
    return node


def redact_body(body: Any, rules: list[dict]) -> RedactionResult:
    """Apply every redact rule to the model-visible text of ``body``.

    ``body`` is never mutated; the result holds the same object when nothing matched.
    """
    compiled: list[tuple[str, "re.Pattern[str]"]] = []
    for rule in rules:
        if not is_redact_rule(rule):
            continue
        rule_id = rule.get("rule_id") or rule.get("id") or "unknown"
        try:
            compiled.append((rule_id, re.compile(rule["match_pattern"], re.IGNORECASE)))
        except re.error as exc:
            log.warning("guard.redaction.bad_pattern", rule_id=rule_id, error_type=type(exc).__name__)
    counts: dict[str, dict[str, int]] = {}
    if not compiled or not isinstance(body, dict):
        return RedactionResult(body=body, counts=counts)
    out, changed = dict(body), False
    for key in C.REDACT_TOP_LEVEL_FIELDS:
        if key in body:
            new = _walk(body[key], compiled, counts)
            if new is not body[key]:
                out[key] = new
                changed = True
    return RedactionResult(body=out if changed else body, counts=counts)
