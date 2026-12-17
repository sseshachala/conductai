# Security baseline

Technical baseline for contributors and reviewers. It states the rules the code
is held to and links the document that holds the detail. Where no detailed
document exists, the gap is named so it can be closed rather than assumed.

| Area | Baseline rule | Detail | Enforced by |
|---|---|---|---|
| Tenant isolation | Every query that returns tenant data is scoped by the caller's workspace or organization, resolved server-side from the authenticated identity, never from a client-supplied id alone. | `apps/api/app/core/auth.py` (`get_guard_org_id`); `workspace_id` foreign keys in [database schema](../mental-models/11-database-schema.md) | Review checklist ("permissions/tenant boundaries" in [CONTRIBUTING.md](../../CONTRIBUTING.md)); cross-tenant tests |
| Secret redaction | Secrets are redacted before output, persistence, export and transmission, including exception text. Logging uses stable event names and safe metadata. | [Redaction coverage](data-protection-and-audit-evidence.md#redaction-coverage); [CredentialStore log safety](../mental-models/10-auth-crypto.md#credentialstore--log-safety); [CONTRIBUTING.md coding standards](../../CONTRIBUTING.md#coding-standards) | `log-redaction` check in the Source quality workflow (warn-first); secret-canary tests |
| Credential storage | Credentials are encrypted with AES-256-GCM before the database write and decrypted only at the point of use. API keys and run tokens are stored as SHA-256 hashes. | [Auth and crypto](../mental-models/10-auth-crypto.md); `apps/api/app/core/crypto.py`; [sandbox credential isolation](../modules/security/threat-model.md#sandbox-credentials) | Review; crypto tests |
| Authorization | Every endpoint authenticates the caller; every new endpoint also declares `Depends(require_permission("<seeded permission>"))`. `require_workspace_role` is legacy. | [Authentication and access control standard](../team-os/standards/auth.md); permission list in [CLAUDE.md](../../CLAUDE.md); `require_permission` in `apps/api/app/core/auth.py` | Review checklist; endpoint tests |
| Retention and deletion | Audit retention is configurable and off by default; archiving honors legal holds; audit rows are compacted or archived, not silently deleted. | [Audit retention](audit-retention.md); [retention, archive and legal hold](data-protection-and-audit-evidence.md#retention-archive-and-legal-hold) | Retention tests |
| Auditable changes | Policy and configuration changes write hash-chained audit events that can be verified independently. | [Audit log verification](../audit-log-verification.md); [signed checkpoints](audit-checkpoints.md); [data protection and audit evidence](data-protection-and-audit-evidence.md) | `alembic check` drift test; chain verification command |

## Known gaps

These are documentation gaps, not statements that the controls are absent.

- **Tenant isolation** has no single document. Isolation is described only through schema notes and the review checklist. A short design note listing the scoping dependency per router family and the cross-tenant test pattern is needed.
- **Data deletion** (customer-initiated deletion of non-audit data such as runs, credentials and workflow history) is not documented end to end; only audit retention is. The deletion paths and their audit events should be inventoried.
- **Auditable changes for non-Guard settings** (for example workflow edits) are covered by the `AuditLog` model, but no document lists which mutations emit audit events.

## Automated checks

The `Source quality` workflow runs two advisory checks on changed lines
(`tools/source-quality/check_code_quality.py`, rules in
[CONTRIBUTING.md](../../CONTRIBUTING.md#file-size-and-module-boundaries)). They
catch obvious cases only and do not replace review of redaction and tenant
boundaries.
