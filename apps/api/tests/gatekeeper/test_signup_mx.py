"""signup.no_mx: mail-less domains flagged; DNS errors never alert; cached; capped."""
from datetime import datetime, timezone
from unittest.mock import patch

import dns.exception
import dns.resolver
import fakeredis
import pytest

from app.modules.gatekeeper import mx_constants as M
from app.modules.gatekeeper import phase1_constants as C
from app.modules.gatekeeper.rules import signup_mx
from app.modules.gatekeeper.signup_counters import record_domain
from app.modules.gatekeeper.types import RuleContext

NOW = datetime(2026, 12, 21, 4, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "gatekeeper_enabled", True)


def _fake_dns(table):
    """table: {(domain, rtype): True | 'nx' | 'noanswer' | 'timeout'}"""
    def resolve(domain, rtype, lifetime=None):
        v = table.get((domain, rtype), "noanswer")
        if v is True:
            return object()
        raise {"nx": dns.resolver.NXDOMAIN, "noanswer": dns.resolver.NoAnswer,
               "timeout": dns.exception.Timeout}[v]()
    return patch.object(signup_mx.dns.resolver, "resolve", side_effect=resolve)


def _ctx(r):
    return RuleContext(db=None, redis=r, now=NOW, http_counts=lambda m: {})


def _seed(r, domain, n):
    for _ in range(n):
        record_domain(C.SIGNUP_KIND_CREATED, domain, redis=r, now=NOW.timestamp())


def test_verdicts():
    with _fake_dns({("good.com", "MX"): True, ("aonly.com", "A"): True, ("gone.test", "MX"): "nx",
                    ("slow.com", "MX"): "timeout"}):
        assert signup_mx.mail_verdict("good.com") == M.HAS_MAIL
        assert signup_mx.mail_verdict("aonly.com") == M.HAS_MAIL      # implicit MX
        assert signup_mx.mail_verdict("gone.test") == M.NO_MAIL
        assert signup_mx.mail_verdict("nomail.com") == M.NO_MAIL
        assert signup_mx.mail_verdict("slow.com") is None             # unknown, not bad


def test_rule_flags_mailless_domains_and_ignores_good_and_unknown():
    r = fakeredis.FakeRedis()
    _seed(r, "fakeco-xyz.test", 3)
    _seed(r, "good.com", 5)
    _seed(r, "slow.com", 2)
    with _fake_dns({("good.com", "MX"): True, ("fakeco-xyz.test", "MX"): "nx", ("slow.com", "MX"): "timeout"}):
        out = signup_mx.signup_no_mx(_ctx(r))
    assert len(out) == 1
    f = out[0]
    assert f.severity == "critical" and f.evidence == {"domains": ["fakeco-xyz.test"], "count": 3}
    assert "@" not in f.detail


def test_verdict_cached_and_allowlist_skipped():
    r = fakeredis.FakeRedis()
    _seed(r, "gmail.com", 9)
    _seed(r, "nomail.test", 1)
    with _fake_dns({}) as res:
        first = signup_mx.signup_no_mx(_ctx(r))
        calls = res.call_count
        second = signup_mx.signup_no_mx(_ctx(r))
    assert first and first[0].severity == "warning"
    assert second == first and res.call_count == calls            # cached
    assert all(c.args[0] != "gmail.com" for c in res.call_args_list)  # big providers never looked up


def test_lookups_capped_per_run():
    r = fakeredis.FakeRedis()
    for i in range(M.MX_MAX_LOOKUPS_PER_RUN + 10):
        _seed(r, f"d{i}.test", 1)
    with _fake_dns({}) as res:
        signup_mx.signup_no_mx(_ctx(r))
    looked_up = {c.args[0] for c in res.call_args_list}
    assert len(looked_up) == M.MX_MAX_LOOKUPS_PER_RUN


def test_no_signups_no_dns():
    with _fake_dns({}) as res:
        assert signup_mx.signup_no_mx(_ctx(fakeredis.FakeRedis())) == []
    res.assert_not_called()


def test_registered():
    from app.modules.gatekeeper.registry import all_rules
    assert "signup.no_mx" in {x.id for x in all_rules()}
