"""Human-readable output for `conduct guard tool` setup previews and verification (#2696)."""
from __future__ import annotations

import difflib
import re

_SECRETS = (
    (re.compile(r"cond_[a-z]+_[A-Za-z0-9_\-]+"), "cond_***"),
    (re.compile(r"(?i)(bearer\s+)[^\s\"']+"), r"\1***"),
    (re.compile(r"(?i)(\"(?:[a-z_]*token|[a-z_]*key|authorization|password|secret)\"\s*:\s*\")[^\"]*"), r"\1***"),
    (re.compile(r"(?i)((?:[a-z_]*token|[a-z_]*key|password|secret)\s*=\s*\")[^\"]*"), r"\1***"),
)


def redact(text):
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def render_preview(tool, changes, remove):
    """Redacted unified diffs of planned edits; nothing has been written."""
    verb = "remove" if remove else "set up"
    lines = [f"Preview: `conduct guard tool {'remove' if remove else 'setup'} --tool {tool}` would {verb} "
             f"these Conduct-owned entries. Nothing was written."]
    if not changes:
        lines.append("  No configuration changes are needed.")
    for path, change in sorted(changes.items()):
        diff = difflib.unified_diff(redact(change["before"]).splitlines(), redact(change["after"]).splitlines(),
                                    fromfile=f"{path} (current)" if change["before"] else "/dev/null",
                                    tofile=f"{path} (planned)", lineterm="")
        lines.extend(diff)
    if not remove:
        lines.append("Gateway: when a Gateway is configured, setup also writes Conduct's own environment file "
                     "under ~/.conduct and a marked source line in your shell profile; those are not shown here.")
    lines.append("Entries Conduct does not own are preserved. Credentials are redacted in this preview.")
    return "\n".join(lines)


_LABEL = {
    "configured": "yes (Conduct-managed entries present)",
    "partial": "partly (no Conduct pre-tool hook)",
    "not_configured": "no",
    "not_installed": "tool not found on this device",
    "unreadable": "unknown (configuration unreadable; nothing changed)",
    "observed": "yes",
    "stale": "not recently",
    "not_observed": "no installation-linked hook activity recorded",
    "denied": "unknown (evidence lookup denied)",
    "offline": "unknown (API unreachable)",
    "unsupported": "unsupported",
    "error": "unknown (lookup failed)",
    "verified": "yes",
    "unconfirmed": "not confirmed by the API",
    "failed": "FAILED",
    "not_run": "not run",
}


def render_verify(report):
    configured, observed, verified = report["configured"], report["observed"], report["verified"]
    install = (report.get("installation_id") or "unknown")[:12]
    surfaces = [name for name in ("hooks", "mcp", "gateway") if configured.get(name)]
    lines = [f"{report['tool']} verification (installation {install}, checked {report['checked_at']})"]
    detail = f" — {', '.join(surfaces)}" if surfaces else ""
    if configured.get("gateway_connection_status"):
        detail += f"; gateway connection: {configured['gateway_connection_status']}"
    lines.append(f"  Configured: {_LABEL.get(configured['state'], configured['state'])}{detail}")
    seen = f" — last {observed['last_observed_at']}" if observed.get("last_observed_at") else ""
    lines.append(f"  Observed:   {_LABEL.get(observed['state'], observed['state'])}{seen}")
    if verified["state"] == "verified":
        lines.append(f"  Verified:   yes — allow and block recorded at {verified['verified_at']} "
                     f"(rule {verified.get('rule_id')}, policy hash {verified.get('policy_hash') or 'unknown'})")
    else:
        lines.append(f"  Verified:   {_LABEL.get(verified['state'], verified['state'])}"
                     + (f" — {verified['reason']}" if verified.get("reason") else ""))
    if report["enforcement_verified"]:
        lines.append(f"  Proven: {verified['proves']}")
    else:
        lines.append("  Enforcement is NOT verified for this installation. Configuration alone is not protection.")
    lines.append(f"Record: {report['record_path']}")
    return "\n".join(lines)
