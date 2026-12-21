"""Probe evaluation and GitHub-finding classification (mocked, no network)."""
from __future__ import annotations

import github_findings as gf
import probes
import pytest
from constants import FAIL, MAX_COUNTED_4XX_PER_RUN, PASS, UNAVAILABLE
from http_client import Response

BASES = {"api": "https://api.example.test", "web": "https://web.example.test",
         "gateway": "https://gw.example.test"}

HEALTHY = {
    "/health": 200, "/docs": 404, "/redoc": 404, "/openapi.json": 404,
    "/webhooks/clerk": 400, "/webhooks/github": 401, "/webhooks/vercel": 400,
    "/playbooks/submit": 403,
}


def fake_request(overrides=None, web_headers=None):
    table = {**HEALTHY, **(overrides or {})}
    calls = []

    def _req(method, url, json_body=None):
        calls.append((method, url, json_body))
        if not url.startswith(BASES["api"]):  # HSTS URLs on public hosts
            hdrs = {"strict-transport-security": "max-age=63072000"} if web_headers is None else web_headers
            return Response(200, hdrs)
        path = url[len(BASES["api"]):]
        status = table[path]
        return Response(status, {}) if status is not None else Response(None, {}, "URLError")

    _req.calls = calls
    return _req


def _by_name(results):
    return {r.name: r for r in results}


def test_healthy_site_all_pass_and_limiter_budget_respected():
    req = fake_request()
    results, counted = probes.run_probes(BASES, request=req, tls_days=lambda h: 80.0)
    assert all(r.status == PASS for r in results), [r for r in results if r.status != PASS]
    assert counted < MAX_COUNTED_4XX_PER_RUN
    assert len([r for r in results if r.name.startswith("tls cert")]) == 7
    submit = next(c for c in req.calls if c[1].endswith("/playbooks/submit"))
    assert submit[0] == "POST" and submit[2]["recaptcha_token"] == "fake"


def test_worst_case_counted_is_below_budget():
    assert probes.worst_case_counted(probes.api_probes() + probes.web_probes()) < MAX_COUNTED_4XX_PER_RUN


@pytest.mark.parametrize("path,status,name", [
    ("/openapi.json", 200, "api /openapi.json hidden"),
    ("/docs", 302, "api /docs hidden"),
    ("/webhooks/clerk", 200, "clerk webhook rejects unsigned"),
    ("/webhooks/clerk", 401, "clerk webhook rejects unsigned"),
    ("/webhooks/github", 204, "github webhook rejects unsigned"),
    ("/webhooks/vercel", 500, "vercel webhook rejects unsigned"),
    ("/playbooks/submit", 201, "anonymous playbook submit blocked"),
    ("/playbooks/submit", 422, "anonymous playbook submit blocked"),
    ("/health", 503, "api health"),
    ("/health", None, "api health"),
])
def test_regressions_fail(path, status, name):
    results, _ = probes.run_probes(BASES, request=fake_request({path: status}),
                                   tls_days=lambda h: 80.0)
    r = _by_name(results)[name]
    assert r.status == FAIL
    if status and 200 <= status < 300:
        assert "accepted" in r.detail


def test_any_4xx_accepted_for_github_and_vercel():
    results, _ = probes.run_probes(
        BASES, request=fake_request({"/webhooks/github": 422, "/webhooks/vercel": 403}),
        tls_days=lambda h: 80.0)
    by = _by_name(results)
    assert by["github webhook rejects unsigned"].status == PASS
    assert by["vercel webhook rejects unsigned"].status == PASS


def test_missing_hsts_fails():
    results, _ = probes.run_probes(BASES, request=fake_request(web_headers={}),
                                   tls_days=lambda h: 80.0)
    hsts = [r for r in results if r.name.startswith("HSTS ")]
    assert {r.name for r in hsts} >= {"HSTS conductai.ai", "HSTS app.conductai.ai",
                                      "HSTS api.conductai.ai", "HSTS gateway.conductai.ai"}
    assert all(r.status == FAIL for r in hsts)


def test_tls_expiry_and_handshake_failure():
    assert probes.evaluate_tls("h", 14.0).status == FAIL
    assert probes.evaluate_tls("h", 14.5).status == PASS
    assert probes.evaluate_tls("h", None, "SSLError").status == FAIL

    def boom(host):
        raise OSError("refused")

    results, _ = probes.run_probes(BASES, request=fake_request(), tls_days=boom)
    tls = [r for r in results if r.name.startswith("tls cert")]
    assert tls and all(r.status == FAIL and "OSError" in r.detail for r in tls)


# --- GitHub findings ---------------------------------------------------------

def fake_get_json(responses):
    def _get(url, headers):
        assert headers["Authorization"].startswith("Bearer ")
        for marker, value in responses.items():
            if marker in url:
                return value
        raise AssertionError(url)
    return _get


def test_findings_filtering_and_unavailable():
    leaked = "AKIA" + "EXAMPLEEXAMPLE12"
    get = fake_get_json({
        "dependabot/alerts": (200, [
            {"number": 1, "security_advisory": {"severity": "critical", "ghsa_id": "GHSA-x"},
             "dependency": {"package": {"name": "lodash"}}},
            {"number": 2, "security_advisory": {"severity": "medium"}},
        ], ""),
        "code-scanning/alerts": (200, [
            {"number": 7, "rule": {"id": "py/sqli", "security_severity_level": "high"}},
            {"number": 8, "rule": {"id": "py/style", "severity": "note"}},
            {"number": 9, "rule": {"id": "js/err", "severity": "error"}},
        ], ""),
        "secret-scanning/alerts": (403, None, ""),
    })
    sets = gf.fetch_all(api_url="https://gh.test", repo="o/r", token="t" * 10, get_json=get)
    dep, code, secret = sets
    assert dep.result.status == FAIL and set(dep.findings) == {"dependabot:1"}
    assert set(code.findings) == {"code_scanning:7", "code_scanning:9"}
    assert secret.result.status == UNAVAILABLE and not secret.findings
    assert leaked not in repr(sets)


def test_secret_label_never_contains_secret_value():
    leaked = "ghp_" + "A" * 36
    get = fake_get_json({
        "dependabot": (200, [], ""), "code-scanning": (200, [], ""),
        "secret-scanning": (200, [{"number": 3, "secret": leaked,
                                   "secret_type_display_name": "GitHub PAT"}], ""),
    })
    sets = gf.fetch_all(api_url="https://gh.test", repo="o/r", token="t" * 10, get_json=get)
    assert sets[2].findings == {"secret_scanning:3": "GitHub PAT"}
    assert leaked not in repr(sets)


def test_findings_without_token_are_unavailable():
    sets = gf.fetch_all(api_url="https://gh.test", repo="o/r", token="")
    assert all(s.result.status == UNAVAILABLE for s in sets)


def test_findings_pagination():
    pages = {1: [{"number": i, "security_advisory": {"severity": "high"}} for i in range(100)],
             2: [{"number": 100, "security_advisory": {"severity": "high"}}]}

    def get(url, headers):
        if "dependabot" not in url:
            return 200, [], ""
        page = int(url.rsplit("page=", 1)[1])
        return 200, pages.get(page, []), ""

    dep = gf.fetch_all(api_url="https://gh.test", repo="o/r", token="t" * 10, get_json=get)[0]
    assert len(dep.findings) == 101
