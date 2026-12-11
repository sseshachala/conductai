"""Contract tests for app.contracts (E01-S04, #2681). Pure; no DB."""
from __future__ import annotations

import typing
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.contracts import (
    Actor, Admission, Correlation, IdempotencyConflict, InMemoryEventDeduper,
    Provenance, UnsupportedSchemaVersion, build_event, parse_event,
)
from app.contracts import constants as C
from app.contracts.events import Actor as _A, Provenance as _P

WS = uuid4()


def _event(**over):
    kw = dict(
        event_id=uuid4(), event_type="guard.decision.recorded", workspace_id=WS,
        actor=Actor(type="user", id="user_123"),
        correlation=Correlation(request_id="req-1"),
        provenance=Provenance(source="gateway", emitter="guard.gateway"),
        payload={"decision": "block", "rule_id": "r1"},
    )
    kw.update(over)
    return build_event(**kw)


def test_builds_with_all_required_fields():
    e = _event(installation_id="inst-1")
    d = e.model_dump(mode="json")
    for f in ("schema_version", "event_id", "event_type", "occurred_at", "recorded_at",
              "workspace_id", "installation_id", "actor", "correlation", "provenance", "redaction"):
        assert d[f] is not None
    assert e.redaction.state == "not_required"


@pytest.mark.parametrize("field", ["event_id", "event_type", "workspace_id", "actor",
                                   "correlation", "provenance", "redaction",
                                   "occurred_at", "recorded_at"])
def test_missing_required_field_rejected(field):
    data = _event().model_dump(mode="json")
    data.pop(field)
    with pytest.raises(ValidationError):
        parse_event(data)


def test_tenant_field_required_and_typed():
    data = _event().model_dump(mode="json")
    data["workspace_id"] = None
    with pytest.raises(ValidationError):
        parse_event(data)
    data["workspace_id"] = "not-a-uuid"
    with pytest.raises(ValidationError):
        parse_event(data)


def test_request_id_required():
    data = _event().model_dump(mode="json")
    data["correlation"] = {}
    with pytest.raises(ValidationError):
        parse_event(data)


def test_naive_timestamp_rejected():
    data = _event().model_dump(mode="json")
    data["occurred_at"] = "2026-12-11T10:00:00"
    with pytest.raises(ValidationError):
        parse_event(data)


@pytest.mark.parametrize("bad", ["Guard.Decision", "nodot", "a..b", "guard.Decision.x", ""])
def test_bad_event_type_rejected(bad):
    with pytest.raises(ValidationError):
        _event(event_type=bad)


def test_literals_match_constants():
    assert set(typing.get_args(_A.model_fields["type"].annotation)) == C.ACTOR_TYPES
    assert set(typing.get_args(_P.model_fields["source"].annotation)) == C.SOURCE_SURFACES


def test_unknown_major_rejected():
    data = _event().model_dump(mode="json")
    data["schema_version"] = "2.0"
    with pytest.raises(UnsupportedSchemaVersion):
        parse_event(data)


@pytest.mark.parametrize("bad", ["", "1", "v1.0", "1.0.0", "x.y"])
def test_malformed_version_rejected(bad):
    data = _event().model_dump(mode="json")
    data["schema_version"] = bad
    with pytest.raises(UnsupportedSchemaVersion):
        parse_event(data)


def test_newer_minor_same_major_drops_unknown_fields():
    data = _event().model_dump(mode="json")
    data["schema_version"] = "1.9"
    data["future_field"] = {"x": 1}
    e = parse_event(data)
    assert not hasattr(e, "future_field")


def test_unknown_field_same_version_rejected():
    data = _event().model_dump(mode="json")
    data["surprise"] = 1
    with pytest.raises(ValidationError):
        parse_event(data)


def test_roundtrip_stable():
    e = _event()
    assert parse_event(e.model_dump(mode="json")) == e


SECRET_PAYLOADS = [
    {"cmd": "export AWS=AKIAABCDEFGHIJKLMNOP"},
    {"nested": {"deep": ["ok", "ghp_" + "a" * 36]}},
    {"password": "hunter2hunter2"},
    {"headers": {"Authorization": "Bearer abc"}},
    {"note": "key sk-" + "a" * 30},
]
LEAKS = ("AKIAABCDEFGHIJKLMNOP", "hunter2hunter2", "ghp_" + "a" * 36, "sk-" + "a" * 30)


@pytest.mark.parametrize("payload", SECRET_PAYLOADS)
def test_build_event_redacts_and_marks(payload):
    e = _event(payload=payload)
    assert e.redaction.state == "redacted" and e.redaction.redacted_fields
    blob = str(e.model_dump())
    for leak in LEAKS:
        assert leak not in blob


@pytest.mark.parametrize("payload", SECRET_PAYLOADS)
def test_direct_construction_with_secret_refused(payload):
    data = _event().model_dump(mode="json")
    data["payload"] = payload
    with pytest.raises(ValidationError) as ei:
        parse_event(data)
    for leak in LEAKS:
        assert leak not in str(ei.value)


def test_non_secret_numeric_token_count_untouched():
    e = _event(payload={"token_count": 42, "tokens_saved": "12"})
    assert e.payload == {"token_count": 42, "tokens_saved": "12"}
    assert e.redaction.state == "not_required"


def test_replay_is_duplicate_even_with_new_recorded_at():
    d = InMemoryEventDeduper()
    e = _event()
    assert d.admit(e) is Admission.ACCEPTED
    replay = e.model_copy(update={"recorded_at": datetime.now(timezone.utc)})
    assert d.admit(replay) is Admission.DUPLICATE


def test_same_id_different_content_conflicts():
    d = InMemoryEventDeduper()
    e = _event()
    d.admit(e)
    with pytest.raises(IdempotencyConflict):
        d.admit(e.model_copy(update={"payload": {"decision": "allow"}}))


def test_dedup_is_tenant_scoped():
    d = InMemoryEventDeduper()
    e = _event()
    d.admit(e)
    assert d.admit(e.model_copy(update={"workspace_id": uuid4()})) is Admission.ACCEPTED


def test_replay_stream_dedups_to_unique_set():
    d = InMemoryEventDeduper()
    evs = [_event() for _ in range(5)]
    results = [d.admit(e) for e in evs + evs + evs[:2]]
    assert results.count(Admission.ACCEPTED) == 5
    assert results.count(Admission.DUPLICATE) == 7
