"""Versioned plan/feature/limit matrix (E01-S03, #2680).

Values mirror what the code enforced before this module existed
(trial_seed.py, trial_upstream.py). Changing a value requires a new
MATRIX_VERSION entry; never edit a published version in place.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from app.modules.entitlements import constants as c


@dataclass(frozen=True)
class PlanSpec:
    plan: str
    features: Mapping[str, str]            # feature id -> capability class
    limits: Mapping[str, float | int | None] = field(default_factory=dict)


_FREE_FOREVER = {
    c.FEATURE_POLICY_ENFORCEMENT: c.CLASS_FREE_FOREVER,
    c.FEATURE_AUDIT_TRAIL: c.CLASS_FREE_FOREVER,
    c.FEATURE_AUDIT_EXPORT: c.CLASS_FREE_FOREVER,
    c.FEATURE_BYO_PROVIDER_KEY: c.CLASS_PROVIDER_USAGE,
}

_TRIAL_LIMITS = {
    c.LIMIT_TRIAL_DAYS: 7,                # trial_seed.TRIAL_DAYS (public copy says 14: owner decision)
    c.LIMIT_TRIAL_RPM: 60,
    c.LIMIT_TRIAL_TPM: 100_000,
    c.LIMIT_TRIAL_MONTHLY_USD: 2.0,
    c.LIMIT_TRIAL_HARD_USD: 2.0,
    c.LIMIT_TRIAL_DAILY_REQUESTS: 200,
    c.LIMIT_TRIAL_CAP_WINDOW_HOURS: 24,
}

_V1: dict[str, PlanSpec] = {
    c.PLAN_FREE: PlanSpec(c.PLAN_FREE, MappingProxyType(dict(_FREE_FOREVER))),
    c.PLAN_FREE_TRIAL: PlanSpec(
        c.PLAN_FREE_TRIAL,
        MappingProxyType({**_FREE_FOREVER, c.FEATURE_TRIAL_FUNDED_UPSTREAM: c.CLASS_TRIAL_CREDIT}),
        MappingProxyType(dict(_TRIAL_LIMITS)),
    ),
}

MATRICES: Mapping[str, Mapping[str, PlanSpec]] = MappingProxyType(
    {"1": MappingProxyType(_V1)}
)


def get_matrix(version: str = c.MATRIX_VERSION) -> Mapping[str, PlanSpec]:
    try:
        return MATRICES[version]
    except KeyError:
        raise ValueError(f"unknown entitlement matrix version: {version!r}") from None


def spec_for(plan: str | None, version: str = c.MATRIX_VERSION) -> PlanSpec:
    matrix = get_matrix(version)
    return matrix.get(plan or "", matrix[c.FALLBACK_PLAN])
