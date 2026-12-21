"""Entry point: python scripts/security_monitor/run.py

Exit status 1 when a live-site probe newly fails (a persisting failure is
reported once), when a new GitHub finding
appears, or when a state-change alert could not be delivered to Slack.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import alerting
import github_findings
import probes
import state as state_mod
from constants import (
    DEFAULT_API_BASE,
    DEFAULT_GATEWAY_BASE,
    DEFAULT_GITHUB_API_URL,
    DEFAULT_STATE_FILE,
    DEFAULT_WEB_BASE,
    ENV_API_BASE,
    ENV_FINDINGS_TOKEN,
    ENV_GATEWAY_BASE,
    ENV_GITHUB_API_URL,
    ENV_GITHUB_REPOSITORY,
    ENV_GITHUB_TOKEN,
    ENV_RUN_URL,
    ENV_SLACK_WEBHOOK,
    ENV_STATE_FILE,
    ENV_STEP_SUMMARY,
    ENV_WEB_BASE,
    UNAVAILABLE,
)
from redact import redact


def log(event: str, secrets: tuple[str, ...] = (), **fields: object) -> None:
    """Structured, redacted one-line JSON log."""
    payload = {"event": event, **{k: redact(v, secrets) for k, v in fields.items()}}
    print(json.dumps(payload, sort_keys=True), flush=True)


def main(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ if env is None else env)
    slack_url = env.get(ENV_SLACK_WEBHOOK, "")
    token = env.get(ENV_FINDINGS_TOKEN) or env.get(ENV_GITHUB_TOKEN, "")
    secrets = tuple(s for s in (slack_url, token) if s)
    bases = {
        "api": env.get(ENV_API_BASE) or DEFAULT_API_BASE,
        "web": env.get(ENV_WEB_BASE) or DEFAULT_WEB_BASE,
        "gateway": env.get(ENV_GATEWAY_BASE) or DEFAULT_GATEWAY_BASE,
    }
    state_path = Path(env.get(ENV_STATE_FILE) or DEFAULT_STATE_FILE)
    prev = state_mod.load(state_path)

    probe_results, counted = probes.run_probes(bases)
    finding_sets = github_findings.fetch_all(
        api_url=env.get(ENV_GITHUB_API_URL) or DEFAULT_GITHUB_API_URL,
        repo=env.get(ENV_GITHUB_REPOSITORY, ""),
        token=token,
    )
    unavailable = {src for (src, _t, _p), fs in zip(github_findings.SOURCES, finding_sets)
                   if fs.result.status == UNAVAILABLE}
    current_findings: dict[str, str] = {}
    for fs in finding_sets:
        current_findings.update(fs.findings)
    findings = state_mod.merge_findings(prev, current_findings, unavailable)

    persisted = state_mod.carry_unavailable(prev, probe_results)
    changes = state_mod.diff(prev, persisted, findings)
    results = probe_results + [fs.result for fs in finding_sets]
    for r in results:
        log("check", secrets, name=r.name, status=r.status, detail=r.detail)

    notes: list[str] = []
    delivered = True
    if changes.any:
        text = alerting.format_message(changes, env.get(ENV_RUN_URL, ""))
        ok, note = alerting.post_slack(slack_url, text)
        notes.append(note)
        log("alert", secrets, delivered=ok, note=note)
        if slack_url and not ok:
            delivered = False  # keep old state so the next run retries the alert
    if unavailable:
        notes.append("unavailable (not a failure): " + ", ".join(sorted(unavailable)))

    if delivered:
        state_mod.save(state_path, state_mod.build_state(persisted, findings))

    summary_path = env.get(ENV_STEP_SUMMARY)
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(alerting.summary_markdown(results, changes, counted, findings, notes))

    # Fail (and so email) only on change: a persisting failure was already
    # reported once; failing every 15 minutes would bury the next real one.
    exit_code = 1 if (changes.new_failures or changes.new_findings or not delivered) else 0
    log("done", secrets, exit_code=exit_code, counted_4xx=counted,
        new_failures=len(changes.new_failures), new_findings=len(changes.new_findings))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
