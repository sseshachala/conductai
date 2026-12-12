"""Entitlement matrix, service and transition behaviour (E01-S03, #2680). No DB required."""
import pytest

from app.modules.entitlements import constants as c
from app.modules.entitlements.matrix import MATRICES, get_matrix, spec_for
from app.modules.entitlements.service import (
    capability_class, check_usage, has_feature, limit_for, transition_effects,
)


def test_matrix_is_versioned_and_unknown_version_rejected():
    assert c.MATRIX_VERSION in MATRICES
    assert get_matrix("1") is MATRICES["1"]
    with pytest.raises(ValueError):
        get_matrix("999")
    with pytest.raises(ValueError):
        has_feature(c.PLAN_FREE, c.FEATURE_AUDIT_TRAIL, version="999")


def test_matrix_values_equal_pre_existing_trial_behaviour():
    lim = lambda k: limit_for(c.PLAN_FREE_TRIAL, k)  # noqa: E731
    assert (lim(c.LIMIT_TRIAL_DAYS), lim(c.LIMIT_TRIAL_RPM), lim(c.LIMIT_TRIAL_TPM)) == (14, 60, 100_000)
    assert (lim(c.LIMIT_TRIAL_MONTHLY_USD), lim(c.LIMIT_TRIAL_HARD_USD)) == (2.0, 2.0)
    assert (lim(c.LIMIT_TRIAL_DAILY_REQUESTS), lim(c.LIMIT_TRIAL_CAP_WINDOW_HOURS)) == (200, 24)


def test_every_feature_has_a_valid_class_and_classes_stay_separate():
    for spec in get_matrix().values():
        assert set(spec.features.values()) <= c.CAPABILITY_CLASSES
    assert capability_class(c.PLAN_FREE_TRIAL, c.FEATURE_TRIAL_FUNDED_UPSTREAM) == c.CLASS_TRIAL_CREDIT
    assert capability_class(c.PLAN_FREE, c.FEATURE_AUDIT_TRAIL) == c.CLASS_FREE_FOREVER
    assert capability_class(c.PLAN_FREE, c.FEATURE_BYO_PROVIDER_KEY) == c.CLASS_PROVIDER_USAGE


def test_free_forever_has_no_trial_credit_or_expiry():
    assert not has_feature(c.PLAN_FREE, c.FEATURE_TRIAL_FUNDED_UPSTREAM)
    assert spec_for(c.PLAN_FREE).limits == {}
    for plan in (c.PLAN_FREE, c.PLAN_FREE_TRIAL):
        for feat in c.PROTECTED_FEATURES:
            assert has_feature(plan, feat)


@pytest.mark.parametrize("plan", [None, "", "pro", "enterprise", "mystery"])
def test_unknown_plan_falls_back_to_free_never_trial_credit(plan):
    assert not has_feature(plan, c.FEATURE_TRIAL_FUNDED_UPSTREAM)
    assert has_feature(plan, c.FEATURE_POLICY_ENFORCEMENT)


def test_check_usage_boundaries():
    cap = limit_for(c.PLAN_FREE_TRIAL, c.LIMIT_TRIAL_DAILY_REQUESTS)
    assert check_usage(c.PLAN_FREE_TRIAL, c.LIMIT_TRIAL_DAILY_REQUESTS, cap).allowed
    over = check_usage(c.PLAN_FREE_TRIAL, c.LIMIT_TRIAL_DAILY_REQUESTS, cap + 1)
    assert not over.allowed and over.remaining == 0
    uncapped = check_usage(c.PLAN_FREE, c.LIMIT_TRIAL_DAILY_REQUESTS, 10**9)
    assert uncapped.allowed and uncapped.limit is None


def test_transitions_trial_to_free_only_drops_trial_credit():
    eff = transition_effects(c.PLAN_FREE_TRIAL, c.PLAN_FREE)
    assert eff.lost == {c.FEATURE_TRIAL_FUNDED_UPSTREAM}
    assert eff.retained_protected == c.PROTECTED_FEATURES
    up = transition_effects(c.PLAN_FREE, c.PLAN_FREE_TRIAL)
    assert up.gained == {c.FEATURE_TRIAL_FUNDED_UPSTREAM} and not up.lost


def test_transition_that_would_remove_enforcement_is_rejected(monkeypatch):
    import dataclasses
    from app.modules.entitlements import matrix as m
    bad = dataclasses.replace(spec_for(c.PLAN_FREE), features={c.FEATURE_BYO_PROVIDER_KEY: c.CLASS_PROVIDER_USAGE})
    patched = {**dict(m.MATRICES["1"]), c.PLAN_FREE: bad}
    monkeypatch.setattr(m, "MATRICES", {"1": patched})
    with pytest.raises(ValueError):
        transition_effects(c.PLAN_FREE_TRIAL, c.PLAN_FREE)


def test_trial_seed_and_upstream_constants_come_from_matrix():
    from app.modules.guard import trial_seed, trial_upstream
    assert trial_seed.TRIAL_DAYS == 14 and trial_seed.TRIAL_RPM == 60
    assert trial_upstream.TRIAL_DAILY_CAP == 200 and trial_upstream.TRIAL_CAP_WINDOW_HOURS == 24
