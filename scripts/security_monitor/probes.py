"""Outside-in probe definitions and pure evaluation logic."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

import http_client
from constants import (
    EXTRA_TLS_HOSTS,
    FAIL,
    HSTS_HEADER,
    HSTS_URLS,
    LIMITER_COUNTED_STATUSES,
    MAX_COUNTED_4XX_PER_RUN,
    PASS,
    SUBMIT_PAYLOAD,
    TLS_MIN_DAYS_REMAINING,
    WEBHOOK_PAYLOAD,
)


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str  # PASS / FAIL / UNAVAILABLE
    detail: str
    category: str = "probe"


@dataclass(frozen=True)
class Expect:
    """Accepted status codes: an explicit set, or an inclusive range."""
    codes: frozenset[int] = frozenset()
    low: int | None = None
    high: int | None = None

    def matches(self, status: int | None) -> bool:
        if status is None:
            return False
        if status in self.codes:
            return True
        return self.low is not None and self.high is not None and self.low <= status <= self.high

    def describe(self) -> str:
        if self.low is not None:
            return f"{self.low}-{self.high}"
        return "/".join(str(c) for c in sorted(self.codes))


def exactly(*codes: int) -> Expect:
    return Expect(codes=frozenset(codes))


ANY_4XX = Expect(low=400, high=499)


@dataclass(frozen=True)
class HttpProbe:
    name: str
    method: str
    base: str  # "api" | "web" | "gateway", or "url" when path is an absolute URL
    path: str
    expect: Expect
    body: object | None = None
    require_header: str | None = None


def api_probes() -> list[HttpProbe]:
    return [
        HttpProbe("api health", "GET", "api", "/health", exactly(200)),
        HttpProbe("api /docs hidden", "GET", "api", "/docs", exactly(404)),
        HttpProbe("api /redoc hidden", "GET", "api", "/redoc", exactly(404)),
        HttpProbe("api /openapi.json hidden", "GET", "api", "/openapi.json", exactly(404)),
        HttpProbe("clerk webhook rejects unsigned", "POST", "api", "/webhooks/clerk",
                  exactly(400), body=WEBHOOK_PAYLOAD),
        HttpProbe("github webhook rejects unsigned", "POST", "api", "/webhooks/github",
                  ANY_4XX, body=WEBHOOK_PAYLOAD),
        HttpProbe("vercel webhook rejects unsigned", "POST", "api", "/webhooks/vercel",
                  ANY_4XX, body=WEBHOOK_PAYLOAD),
        HttpProbe("anonymous playbook submit blocked", "POST", "api", "/playbooks/submit",
                  exactly(401, 403), body=SUBMIT_PAYLOAD),
    ]


def web_probes() -> list[HttpProbe]:
    """HSTS on every public URL. ``base="url"`` means ``path`` is absolute."""
    return [HttpProbe(f"HSTS {urlparse(u).hostname}", "GET", "url", u,
                      Expect(low=200, high=399), require_header=HSTS_HEADER)
            for u in HSTS_URLS]


def worst_case_counted(probes: list[HttpProbe]) -> int:
    """Upper bound of limiter-counted 4xx this run can cause on the API host.

    /health is exempt from the limiter; every other API probe is assumed to
    land on a counted status in the worst case.
    """
    return sum(1 for p in probes if p.base == "api" and p.path != "/health")


def evaluate_http(probe: HttpProbe, resp: http_client.Response) -> CheckResult:
    if resp.status is None:
        return CheckResult(probe.name, FAIL, f"no response ({resp.error or 'error'})")
    if not probe.expect.matches(resp.status):
        hint = " (2xx: endpoint accepted the request)" if 200 <= resp.status < 300 else ""
        return CheckResult(probe.name, FAIL,
                           f"got {resp.status}, expected {probe.expect.describe()}{hint}")
    if probe.require_header and not resp.headers.get(probe.require_header):
        return CheckResult(probe.name, FAIL, f"{probe.require_header} header missing")
    return CheckResult(probe.name, PASS, f"{resp.status}")


def evaluate_tls(host: str, days: float | None, error: str | None = None) -> CheckResult:
    name = f"tls cert {host}"
    if days is None:
        return CheckResult(name, FAIL, f"handshake failed ({error or 'error'})")
    if days <= TLS_MIN_DAYS_REMAINING:
        return CheckResult(name, FAIL, f"expires in {days:.1f} days (<= {TLS_MIN_DAYS_REMAINING})")
    return CheckResult(name, PASS, f"{days:.0f} days left")


def run_probes(
    bases: dict[str, str],
    *,
    request: Callable[..., http_client.Response] = http_client.request,
    tls_days: Callable[[str], float] = http_client.tls_days_remaining,
) -> tuple[list[CheckResult], int]:
    """Run every probe. Returns (results, counted_4xx_seen_on_api)."""
    probes = api_probes() + web_probes()
    if worst_case_counted(probes) >= MAX_COUNTED_4XX_PER_RUN:
        raise RuntimeError("probe plan could trip the API probe-burst limiter")
    results: list[CheckResult] = []
    counted = 0
    for probe in probes:
        url = probe.path if probe.base == "url" else bases[probe.base].rstrip("/") + probe.path
        resp = request(probe.method, url, json_body=probe.body)
        if probe.base == "api" and resp.status in LIMITER_COUNTED_STATUSES:
            counted += 1
        results.append(evaluate_http(probe, resp))
    for host in _hosts(bases):
        try:
            results.append(evaluate_tls(host, tls_days(host)))
        except Exception as exc:  # noqa: BLE001
            results.append(evaluate_tls(host, None, type(exc).__name__))
    return results, counted


def _hosts(bases: dict[str, str]) -> list[str]:
    seen: list[str] = []
    for base in [*bases.values(), *(f"https://{h}" for h in EXTRA_TLS_HOSTS)]:
        host = urlparse(base).hostname
        if host and host not in seen and urlparse(base).scheme == "https":
            seen.append(host)
    return seen
