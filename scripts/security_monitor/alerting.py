"""Slack message formatting/posting and the GitHub job-summary table."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable

from constants import SLACK_MAX_LINES, SLACK_TIMEOUT_SECONDS, USER_AGENT
from probes import CheckResult
from redact import redact
from state import Changes


def format_message(changes: Changes, run_url: str = "") -> str:
    lines: list[str] = ["*Conduct security monitor: state change*"]
    for r in changes.new_failures:
        lines.append(f"NEW FAILURE {r.name}: {r.detail}")
    for k, v in sorted(changes.new_findings.items()):
        lines.append(f"NEW FINDING {k} {v}")
    for r in changes.recoveries:
        lines.append(f"RECOVERED {r.name}: {r.detail}")
    for k, v in sorted(changes.resolved_findings.items()):
        lines.append(f"RESOLVED {k} {v}")
    if len(lines) > SLACK_MAX_LINES + 1:
        extra = len(lines) - SLACK_MAX_LINES - 1
        lines = lines[: SLACK_MAX_LINES + 1] + [f"... and {extra} more"]
    if run_url:
        lines.append(f"Run: {run_url}")
    return redact("\n".join(lines))


def _default_post(url: str, payload: bytes) -> int:
    req = urllib.request.Request(url, data=payload, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=SLACK_TIMEOUT_SECONDS) as resp:
        return resp.status


def post_slack(webhook_url: str, text: str, *,
               post: Callable[[str, bytes], int] = _default_post) -> tuple[bool, str]:
    """Post ``text``. Returns (ok, redacted_note). Never echoes the URL."""
    if not webhook_url:
        return False, "SECURITY_SLACK_WEBHOOK_URL not set; Slack skipped"
    try:
        status = post(webhook_url, json.dumps({"text": text}).encode())
    except urllib.error.HTTPError as exc:
        return False, f"Slack post failed: HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Slack post failed: {type(exc).__name__}"
    if 200 <= status < 300:
        return True, "Slack alert sent"
    return False, f"Slack post failed: HTTP {status}"


def _cell(text: str) -> str:
    return redact(text).replace("|", "\\|").replace("\n", " ")


def summary_markdown(results: list[CheckResult], changes: Changes, counted_4xx: int,
                     findings: dict[str, str], notes: list[str]) -> str:
    rows = ["## Security monitor", "",
            "| Category | Check | Status | Detail |", "|---|---|---|---|"]
    for r in results:
        rows.append(f"| {r.category} | {_cell(r.name)} | {r.status.upper()} | {_cell(r.detail)} |")
    rows += ["", f"Limiter-counted 4xx sent to the API this run: {counted_4xx}", ""]
    if findings:
        rows += ["### Open findings", ""]
        rows += [f"- `{_cell(k)}` {_cell(v)}" for k, v in sorted(findings.items())]
        rows.append("")
    rows.append("### State change")
    rows.append("")
    if changes.any:
        rows += [f"- new failures: {len(changes.new_failures)}",
                 f"- recoveries: {len(changes.recoveries)}",
                 f"- new findings: {len(changes.new_findings)}",
                 f"- resolved findings: {len(changes.resolved_findings)}"]
    else:
        rows.append("- none (no alert sent)")
    rows += ["", *[f"- {_cell(n)}" for n in notes]]
    return "\n".join(rows) + "\n"
