"""Display paths must pick the same pack version enforcement does.

Ordering skill_packs.version as text made "2.9.0" the latest conduct-base
while enforcement served 2.19.1 (2026-12-16).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.modules.guard import policy_engine


def _pack(slug, version):
    return SimpleNamespace(slug=slug, version=version)


def test_latest_per_slug_compares_versions_numerically():
    rows = [_pack("conduct-base", v) for v in ("2.9.0", "2.19.1", "2.10.0", "2.19.0")]
    rows += [_pack("conduct-owasp", "1.2.0"), _pack("conduct-owasp", "1.10.0")]
    latest = policy_engine.latest_per_slug(rows)
    assert [(p.slug, p.version) for p in latest] == [("conduct-base", "2.19.1"), ("conduct-owasp", "1.10.0")]


def test_latest_pack_picks_the_numerically_highest_version():
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [("2.9.0",), ("2.19.1",), ("2.10.0",)]
    db.get.side_effect = lambda _model, key: _pack(*key)
    assert policy_engine.latest_pack(db, "conduct-base").version == "2.19.1"


def test_latest_pack_honors_a_pinned_version():
    db = MagicMock()
    db.get.side_effect = lambda _model, key: _pack(*key)
    assert policy_engine.latest_pack(db, "conduct-base", "2.9.0").version == "2.9.0"
    db.query.assert_not_called()
