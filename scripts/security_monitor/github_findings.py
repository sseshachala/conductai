"""Open GitHub security findings (Dependabot, code scanning, secret scanning).

Only identifiers and short labels are kept. Secret-scanning alert payloads
carry the leaked value in ``secret``; it is never read into a label.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import http_client
from constants import (
    CODE_SCANNING_SEVERITIES,
    DEPENDABOT_SEVERITIES,
    FAIL,
    GITHUB_API_VERSION,
    GITHUB_MAX_PAGES,
    GITHUB_PER_PAGE,
    PASS,
    UNAVAILABLE,
)
from probes import CheckResult


@dataclass
class FindingSet:
    result: CheckResult
    findings: dict[str, str] = field(default_factory=dict)  # key -> short label


def _dependabot_label(a: dict) -> str:
    sev = (a.get("security_advisory") or {}).get("severity", "?")
    pkg = ((a.get("dependency") or {}).get("package") or {}).get("name", "?")
    ghsa = (a.get("security_advisory") or {}).get("ghsa_id", "")
    return f"{sev} {pkg} {ghsa}".strip()


def _code_scanning_severity(a: dict) -> str:
    rule = a.get("rule") or {}
    return str(rule.get("security_severity_level") or rule.get("severity") or "").lower()


def _code_scanning_label(a: dict) -> str:
    rule = a.get("rule") or {}
    return f"{_code_scanning_severity(a)} {rule.get('id', '?')}"


def _secret_label(a: dict) -> str:
    return str(a.get("secret_type_display_name") or a.get("secret_type") or "secret")


SOURCES: tuple[tuple[str, str, str], ...] = (
    ("dependabot", "dependabot alerts (critical/high)",
     "dependabot/alerts?state=open&severity=" + ",".join(DEPENDABOT_SEVERITIES)),
    ("code_scanning", "code scanning alerts (error/high+)", "code-scanning/alerts?state=open"),
    ("secret_scanning", "secret scanning alerts", "secret-scanning/alerts?state=open"),
)


def keep_alert(source: str, alert: dict) -> bool:
    if source == "dependabot":
        sev = (alert.get("security_advisory") or {}).get("severity", "")
        return str(sev).lower() in DEPENDABOT_SEVERITIES
    if source == "code_scanning":
        return _code_scanning_severity(alert) in CODE_SCANNING_SEVERITIES
    return True


def label_alert(source: str, alert: dict) -> str:
    return {"dependabot": _dependabot_label, "code_scanning": _code_scanning_label,
            "secret_scanning": _secret_label}[source](alert)


def fetch_source(
    source: str,
    title: str,
    path: str,
    *,
    api_url: str,
    repo: str,
    token: str,
    get_json: Callable = http_client.get_json,
) -> FindingSet:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "Authorization": f"Bearer {token}",
    }
    findings: dict[str, str] = {}
    sep = "&" if "?" in path else "?"
    for page in range(1, GITHUB_MAX_PAGES + 1):
        url = f"{api_url.rstrip('/')}/repos/{repo}/{path}{sep}per_page={GITHUB_PER_PAGE}&page={page}"
        status, data, _link = get_json(url, headers)
        if status in (401, 403, 404):
            return FindingSet(CheckResult(title, UNAVAILABLE,
                                          f"HTTP {status} (token scope or feature disabled)",
                                          "github"))
        if status != 200 or not isinstance(data, list):
            return FindingSet(CheckResult(title, UNAVAILABLE,
                                          f"lookup failed ({status or data})", "github"))
        for alert in data:
            if isinstance(alert, dict) and keep_alert(source, alert):
                findings[f"{source}:{alert.get('number', '?')}"] = label_alert(source, alert)
        if len(data) < GITHUB_PER_PAGE:
            break
    status_word = FAIL if findings else PASS
    return FindingSet(CheckResult(title, status_word, f"{len(findings)} open", "github"), findings)


def fetch_all(*, api_url: str, repo: str, token: str,
              get_json: Callable = http_client.get_json) -> list[FindingSet]:
    if not token or not repo:
        return [FindingSet(CheckResult(title, UNAVAILABLE, "no GITHUB_TOKEN/GITHUB_REPOSITORY",
                                       "github")) for _s, title, _p in SOURCES]
    return [fetch_source(s, title, p, api_url=api_url, repo=repo, token=token, get_json=get_json)
            for s, title, p in SOURCES]
