"""Gatekeeper: platform-level detectors that watch Conduct's own production.

Rules live in ``rules/`` and register with ``registry.rule``. The worker runs
``runner.gatekeeper_loop`` every GATEKEEPER_INTERVAL_SECONDS; each finding is
logged and, once per fingerprint per GATEKEEPER_DEDUPE_SECONDS, sent to the
platform Slack alert channel. See docs/reference/gatekeeper.md.
"""
