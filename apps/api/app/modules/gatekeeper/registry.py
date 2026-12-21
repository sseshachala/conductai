"""Rule registry. Rules register at import time via ``@rule(...)``."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.modules.gatekeeper.types import Finding, RuleContext

RuleFn = Callable[[RuleContext], list[Finding]]


@dataclass(frozen=True)
class RegisteredRule:
    id: str
    description: str
    fn: RuleFn

    def __call__(self, ctx: RuleContext) -> list[Finding]:
        return self.fn(ctx)


_RULES: dict[str, RegisteredRule] = {}


def rule(rule_id: str, description: str) -> Callable[[RuleFn], RuleFn]:
    def deco(fn: RuleFn) -> RuleFn:
        if rule_id in _RULES and _RULES[rule_id].fn is not fn:
            raise ValueError(f"duplicate gatekeeper rule id: {rule_id}")
        _RULES[rule_id] = RegisteredRule(rule_id, description, fn)
        return fn
    return deco


def all_rules() -> list[RegisteredRule]:
    import app.modules.gatekeeper.rules  # noqa: F401 - registers rule modules
    return sorted(_RULES.values(), key=lambda r: r.id)
