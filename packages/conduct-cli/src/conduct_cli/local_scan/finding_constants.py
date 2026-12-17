"""Per-rule confidence, limits, manual fixes and assessment vocabulary (#2695).

One confidence vocabulary covers every rule family. Fix text is fixed, never derived
from configuration, and ``conduct scan`` never applies a fix or changes policy.
"""

from enum import Enum

from .constants import Rule

REPORT_SCHEMA_FILE = "scan-report-v1.schema.json"
DOCS_URL = "https://github.com/sseshachala/conductai/blob/main/docs/reference/local-scan.md"
FIXES_DOCS_URL = DOCS_URL + "#fixing-findings"
RERUN_STEP = "Rerun conduct scan to confirm the finding is resolved."
GUARD_DOCS_URL = (
    "https://github.com/sseshachala/conductai/blob/main/docs/reference/"
    "guarded-setup-and-verification.md"
)


class FindingConfidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ConfidenceBasis(str, Enum):
    DECLARED_VALUE = "declared_value"  # A configuration field states the condition.
    PATTERN_MATCH = "pattern_match"  # Field names, options or command shapes match a pattern.
    NAME_HEURISTIC = "name_heuristic"  # Inferred from configured tool names only.
    ABSENCE_OF_EVIDENCE = "absence_of_evidence"  # Something expected was not declared.


# Rule -> (rule revision, confidence, basis). Bump a revision when a rule's logic changes.
RULE_METADATA = {
    Rule.INLINE_CREDENTIAL: (1, FindingConfidence.MEDIUM, ConfidenceBasis.PATTERN_MATCH),
    Rule.INSECURE_TRANSPORT: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.REMOTE_WITHOUT_DECLARED_AUTH: (1, FindingConfidence.LOW, ConfidenceBasis.ABSENCE_OF_EVIDENCE),
    Rule.UNPINNED_PACKAGE: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.INLINE_CODE_LAUNCHER: (1, FindingConfidence.MEDIUM, ConfidenceBasis.PATTERN_MATCH),
    Rule.TLS_VERIFICATION_DISABLED: (1, FindingConfidence.MEDIUM, ConfidenceBasis.PATTERN_MATCH),
    Rule.UNRESTRICTED_CODEX: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.BYPASSED_APPROVAL: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.ALL_TOOLS_PRE_APPROVED: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.CROSS_SERVER_WILDCARD: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.EXCESSIVE_AUTHORITY: (1, FindingConfidence.HIGH, ConfidenceBasis.DECLARED_VALUE),
    Rule.HIGH_RISK_TOOLS_UNAPPROVED: (1, FindingConfidence.LOW, ConfidenceBasis.NAME_HEURISTIC),
}

# Limits for rules whose producer does not already attach one.
DEFAULT_LIMITATIONS = {
    Rule.INLINE_CREDENTIAL: (
        "Detected from credential-like field, argument or query names with a non-placeholder "
        "value; the value is not validated and environment references are not resolved."
    ),
    Rule.INSECURE_TRANSPORT: (
        "The endpoint is not contacted; redirects, proxies and server-side TLS are not verified."
    ),
    Rule.UNRESTRICTED_CODEX: (
        "Codex profiles, project configuration trust and runtime flags are not read."
    ),
    Rule.BYPASSED_APPROVAL: (
        "Runtime flags and project, local and managed settings are not read."
    ),
    Rule.ALL_TOOLS_PRE_APPROVED: (
        "Reads user settings.json only; project, local and managed settings may override it."
    ),
    Rule.CROSS_SERVER_WILDCARD: (
        "Whether the client honors this wildcard form is not verified."
    ),
    Rule.EXCESSIVE_AUTHORITY: (
        "Runtime flags, profiles and effective merged settings are not verified; offered "
        "tools are not listed."
    ),
    Rule.HIGH_RISK_TOOLS_UNAPPROVED: (
        "Categories are inferred from configured tool names and may be incomplete or wrong; "
        "tool behavior is not verified."
    ),
}

# Manual steps per rule. They name settings, never configured values.
FIX_STEPS = {
    Rule.INLINE_CREDENTIAL: (
        "Open the configuration file at the reported location and find the MCP entry by index.",
        "Replace the literal credential with an environment reference or credential store supported by the client.",
        "Rotate the credential if the file was shared, synced or committed.",
    ),
    Rule.INSECURE_TRANSPORT: (
        "Change the MCP entry's endpoint to an HTTPS URL offered by the server operator.",
        "Keep authentication in a header or token reference, not in the URL.",
    ),
    Rule.REMOTE_WITHOUT_DECLARED_AUTH: (
        "Confirm whether the client completes OAuth sign-in for this server.",
        "If not, configure a header or token from an environment reference or credential store.",
    ),
    Rule.UNPINNED_PACKAGE: (
        "Choose a reviewed release of the package the entry launches.",
        "Pin that exact version in the entry's arguments (for example name@1.2.3 or name==1.2.3).",
    ),
    Rule.INLINE_CODE_LAUNCHER: (
        "Move the inline shell or interpreter code into a reviewed script or executable file.",
        "Point the entry's command at that file with explicit arguments.",
    ),
    Rule.TLS_VERIFICATION_DISABLED: (
        "Remove the environment variable or option that disables certificate verification.",
        "Trust the required certificate authority through a supported CA bundle setting.",
    ),
    Rule.UNRESTRICTED_CODEX: (
        "Set sandbox_mode to a restricted mode such as workspace-write.",
        "Set approval_policy to on-request or untrusted.",
    ),
    Rule.BYPASSED_APPROVAL: (
        "Remove permissions.defaultMode bypassPermissions from Claude Code settings.",
        "Review permissions.allow and keep only tools the work needs.",
    ),
    Rule.ALL_TOOLS_PRE_APPROVED: (
        "Replace the server-wide allow rule with the specific tools the work needs.",
        "Add ask or deny rules for tools that change data or run commands.",
    ),
    Rule.CROSS_SERVER_WILDCARD: (
        "Replace the cross-server wildcard allow rule with named servers or tools.",
    ),
    Rule.EXCESSIVE_AUTHORITY: (
        "Restore approval prompts for the client.",
        "Or restrict each MCP server to a listed set of tools.",
    ),
    Rule.HIGH_RISK_TOOLS_UNAPPROVED: (
        "Review the allowed tools of the reported server.",
        "Move command, file-write and network tools to ask rules, or remove them from the allowlist.",
    ),
}

# Rules where Conduct Guard can add runtime approval/policy checks for the client.
# Configuration hygiene rules (credentials, transport, pinning, TLS) are fixed in the file.
GUARD_RULES = frozenset(
    {
        Rule.UNRESTRICTED_CODEX,
        Rule.BYPASSED_APPROVAL,
        Rule.ALL_TOOLS_PRE_APPROVED,
        Rule.CROSS_SERVER_WILDCARD,
        Rule.EXCESSIVE_AUTHORITY,
        Rule.HIGH_RISK_TOOLS_UNAPPROVED,
    }
)
GUARD_SETUP_NOTE = (
    "Optional, after review and sign-in: adds Conduct runtime policy checks for this client. "
    "It does not change the setting this finding names."
)
GUARD_VERIFY_NOTE = (
    "A Conduct MCP entry is configured for this client; verify it after restarting. "
    "Configuration is not proof of enforcement."
)


# Zero findings never reads as "clean" when coverage is partial or the scan failed.
NO_FINDINGS_COMPLETE = (
    "No findings from the inspected configuration. This does not establish security or protection."
)
NO_FINDINGS_PARTIAL = (
    "No findings in the configuration that could be assessed. Coverage is partial: the sources "
    "listed under incomplete coverage were not assessed and may contain risks."
)
NO_FINDINGS_FAILED = (
    "The scan failed, so no configuration was assessed. Zero findings is not a clean result."
)


class CoverageGap(str, Enum):
    """Areas a configuration-only scan never assesses, reported on every assessment."""

    RUNTIME = "running_processes_and_sessions"
    OFFERED_TOOLS = "tools_offered_by_servers"
    ENDPOINT_AUTH = "endpoint_authentication"
    EFFECTIVE_SETTINGS = "effective_merged_settings"
    ENFORCEMENT = "installed_enforcement"


ASSESSMENT_BASIS = "declared_configuration_only"
ASSESSMENT_STATEMENT = (
    "Evidence-backed configuration findings only. This is not a security score, rating or "
    "certification, and no findings does not mean secure."
)
