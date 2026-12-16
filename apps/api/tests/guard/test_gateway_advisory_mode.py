"""The gateway honours workspace advisory mode for rule hits (#2686).

Hooks and MCP already turned block/approval rule hits into recorded warnings
in advisory mode; the gateway enforced them anyway.
"""
from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest

from app.guard import policy
from app.modules.guard.fail_mode_constants import ADVISORY_MESSAGE_PREFIX

RULE = {"rule_id": "no-secret", "match_prompt": "secret-7f3a", "gates": ["prompt"],
        "action": "block", "message": "no secrets"}
BODY = {"messages": [{"role": "user", "content": "here is secret-7f3a"}]}


def _evaluate(rule, advisory):
    with patch.object(policy, "compute_policy", return_value=[rule]), \
         patch.object(policy, "set_workspace_rls"), \
         patch.object(policy, "_workspace_advisory_mode", return_value=advisory):
        return policy.evaluate(str(uuid.uuid4()), "anthropic", "m", BODY, gate="prompt")


@pytest.mark.parametrize("action", ["block", "approval"])
def test_advisory_mode_turns_enforcing_hits_into_warnings(action):
    out = _evaluate({**RULE, "action": action}, advisory=True)
    assert out["action"] == "WARN" and out["advisory"] is True
    assert out["rule_id"] == "no-secret"
    assert out["message"].startswith(ADVISORY_MESSAGE_PREFIX)


def test_enforcing_workspace_still_blocks():
    out = _evaluate(RULE, advisory=False)
    assert out["action"] == "BLOCK" and out["advisory"] is False


def test_unreadable_advisory_setting_means_enforce():
    class _Db:
        def query(self, *_):
            raise RuntimeError("db down")
    assert policy._workspace_advisory_mode(_Db(), str(uuid.uuid4())) is False
