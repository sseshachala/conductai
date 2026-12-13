# Guard policy publishing: reviewed versions, effective vs saved state

Story: #2687 (E02-S02), slice 3, acceptance criterion 3: "Publish policy changes only through
permission-checked reviewed versions; show effective versus saved/stale state." Related: #1335 (Lens
drafting and publishing), #1916 (testing policy changes before publishing). Slice 1 (approval binding)
is in [guard-approvals.md](guard-approvals.md).

## Reconciliation (main 31a0b48e)

How policy worked before this slice:

- **Editing.** The REST endpoints (`routers/policies_write.py`: create, patch, delete, reinstall-base),
  Lens actor tools (`toggle_policy`, `install_pack`), MCP `enable_policy`/`disable_policy`, compliance pack
  install and the onboarding flows all write the live tables directly: `workspace_skill_packs`,
  `workspace_custom_rules` and `guard_rule_overrides`. Each write calls `invalidate_policy_cache`.
- **Versioning.** There was no policy version. `compute_policy` built rules from the live tables and
  cached them in `guard_policy_cache` with `version_hash` = the first 16 hex characters of a SHA-256 of
  the rules. An edit took effect on the next evaluation. The audit chain recorded `policy_created`,
  `policy_updated`, `policy_override_set` and the exception events, but not what was in effect.
- **Delivery.** Every server-side evaluator reads `compute_policy`: the MCP servers and `guard_check`,
  Lens, the LLM gateway (`app/guard/policy.py`, `enforcement.py`), workflow `guard` blocks
  (`runtime/executor.py`), the Verify battery, and the hook sync (`GET /guard/policies/sync`, signed when
  the workspace has a signing key) and member join (`routers/config.py`) payloads. Only hook clients keep
  a local copy of the policy, and only they can be behind.
- **Slice-1 binding.** Approvals store `policy_version` = the `guard_policy_cache.version_hash` for the
  persona when the request was created (`approval_binding.policy_version`).
- **Existing draft/publish pattern.** Gateway profiles v2 (`routers/gateway_profiles_v2.py`) keep a
  `working_copy` and immutable `gateway_profile_revisions`. They publish under row lock, roll back by
  re-pointing `active_revision_id`, and are gated by `platform.credentials.manage`. That covers gateway
  routing, not Guard rules.
- **Client sync state.** `guard_developer_tools` (shown by `list_machines_sync_state`) records whether hooks
  and MCP are registered per developer. It never recorded a policy version.

| Requirement | Before | After slice 3 | Evidence |
|---|---|---|---|
| Edits create a draft | Missing (edits went live at once) | Implemented in reviewed mode: the live tables are the saved draft | `test_evaluator_enforces_published_version_not_draft` |
| Publish creates an immutable reviewed version (who, when, diff summary) | Missing | Implemented (`guard_policy_versions`) | same, `test_http_publish_flow_conflicts_and_rollback` |
| Permission-checked | Partial (`guard.policies.edit` for edits) | New `guard.policies.publish` (admin, security) **and** a signed-in person; agent and machine tokens get 403 | `test_publish_permission_is_seeded_for_admin_and_security_only`, `test_machine_credentials_cannot_publish`, RBAC matrix |
| Reviewed diff is the one published | Missing | `base_version` + `draft_hash` must match, otherwise 409 | `test_publish_conflicts_force_a_new_review` |
| Concurrent publish | n/a | One wins (advisory lock + unique `(workspace_id, version)`), others 409 | `test_concurrent_publish_only_one_wins` |
| Audited | Partial (rule edits only) | `policy_version_published` / `policy_version_rolled_back` in the hash chain, same transaction as the version | `test_publish_and_rollback_write_audit_rows` |
| Evaluator enforces only the published version | Missing | Implemented in `compute_policy` | `test_evaluator_enforces_published_version_not_draft` |
| Rollback | Missing | New version copying an older snapshot | `test_rollback_publishes_a_copy_and_keeps_the_draft` |
| Version bump invalidates older approvals | Missing | `version_hash` = `v<N>-<sha16>` | `test_publish_invalidates_approvals_bound_to_the_older_version` |
| Effective vs saved state | Missing | `GET /guard/policies/publish-state`, `draft-diff`, policy page panel | API tests, `PolicyPublishPanel.test.tsx` |
| Stale clients | Missing | `guard_policy_sync_state` written by hook sync | `test_hook_sync_records_served_version_and_flags_stale_clients` |
| Second-person review rule | Missing | **Not implemented** (deferred) | n/a |
| Lens drafting / replay before publish (#1335, #1916) | Open | Unchanged; they can call these endpoints | n/a |

## Model

- **Saved policy (draft).** The live tables, unchanged. Every existing edit path keeps working.
- **Published version.** `guard_policy_versions` row `N`: an immutable snapshot of the policy *inputs*:
  resolved pack rules in merge order (with pack versions), enabled custom rules, and overrides with their
  exception reason and expiry. Rules are built from the snapshot by the same `build_from_inputs` the live
  path uses, so exception expiry still applies at evaluation time, and a pack catalog update does not
  change the enforced policy until it is published. Nothing updates or deletes version rows.
- **Mode.** A workspace with no version is in **direct** mode: edits apply at once (behavior before this
  slice). Publishing the first version switches it to **reviewed** mode. From then on `compute_policy` serves
  only the latest version. There is no way back to direct mode in this slice.
- **Rollback** is version `N+1` with a copy of an older snapshot (`source = rollback`,
  `rolled_back_from`). History stays linear. Saved draft edits are kept and show as a diff afterwards.
- **Effective hash.** In reviewed mode `guard_policy_cache.version_hash` is `v<N>-<sha16(rules)>`. Every
  publish and rollback changes it, so slice-1 approvals created under an older version are never honored.
  Publish invalidates every cache (DB row, in-process cache, WebSocket and the bus) and warms
  `agent`, `proxy` and `gateway`.

## API

| Endpoint | Permission | Purpose |
|---|---|---|
| `GET /guard/policies/publish-state` | `guard.policies.view` | `mode`, `published` (version, who, when, note, diff summary), `effective_policy_hash`, `draft_hash`, `base_version`, `draft_has_changes`, `clients[]` with `status` (`current` or `stale`), `stale_clients` |
| `GET /guard/policies/draft-diff` | `guard.policies.view` | Rule-level diff of the draft against the published version (added, removed, changed fields with redacted before/after values, pack version changes) plus the `base_version` and `draft_hash` to publish |
| `GET /guard/policies/versions` | `guard.policies.view` | History, newest first (`limit` up to 100) |
| `GET /guard/policies/versions/{n}` | `guard.policies.view` | One version with the effective `agent` and `gateway` rules it produces. 404 for another workspace |
| `POST /guard/policies/publish` | `guard.policies.publish` + signed-in person | Body `{base_version, draft_hash, note?}`. 201 with the new version. 409 `stale_base_version`, `draft_changed`, `no_changes` or `concurrent_publish` (body `detail.code`, `detail.current_version`) |
| `POST /guard/policies/versions/{n}/rollback` | `guard.policies.publish` + signed-in person | Body `{base_version, note?}`. Publishes a copy of `n` as the next version. 404 unknown version, 409 as above |

"Signed-in person" means a console session: `cond_agt_*` and `cond_api_*` tokens, and identities without a
user (Okta machine JWTs), get 403. An agent running with its user's CLI token cannot publish its own change.

Migration `0181_guard_policy_versions` (hand-written) creates `guard_policy_versions`
(`uq_guard_policy_versions_ws_version`, `ck_guard_policy_versions_positive`,
`ck_guard_policy_versions_source`, `fk_guard_policy_versions_workspace`), `guard_policy_sync_state`
(`uq_guard_policy_sync_state_client`, `fk_guard_policy_sync_state_workspace`), and seeds
`guard.policies.publish` for the `admin` and `security` system roles.

## Client sync state

`GET /guard/policies/sync` records, for callers using an agent token minted for the requested workspace,
the published version and effective `agent` hash it served (`guard_policy_sync_state`, keyed by agent
identity). A client is `stale` when it was served an older version (reviewed mode) or a different hash
(direct mode). Server-side surfaces (MCP, Lens, gateway, workflows) evaluate the published version
directly and are never stale.

Limits: this is what the server *served*, not an acknowledgment that the CLI applied it (the CLI is
unchanged). Clerk-token syncs are not recorded (no stable client identity). In direct mode only the `agent`
hash is compared; a gateway-only tool-result rule change is not flagged until it is versioned.

## Web UI

The policies page (`/theguard/policies`) shows `PolicyPublishPanel` above the rule list: "In effect: version
N" with who and when, a "Draft not published" or "Saved policy is in effect" badge, "N clients out of date",
a client list, version history with rollback (confirmation shows "Publish vN as vN+1"), and "Review and
publish", which opens the diff and a change note, then publishes the reviewed `draft_hash`. A 409 shows the
reason and "Reload diff". Without `guard.policies.publish` the button is disabled with the reason. Loading,
error with retry, and 403 states are handled. In direct mode the panel explains that edits apply immediately
and offers "Publish first version".

## Redaction and logging

Change notes are secret-redacted (`redact_secrets`) and capped at 1,000 characters. Stored diff summaries
and audit rows contain rule ids, personas and field names only. Before/after values appear only in the live
draft diff, secret-redacted and truncated. Logs (`guard.policy.version_created`, `guard.policy.warm_failed`,
`guard.policy.sync_state_failed`) carry ids, counts and error class names only.

## Limitations and deferred scope

- Existing and new workspaces stay in direct mode until someone publishes version 1. Enforcing reviewed mode
  for every workspace (bootstrapping version 1 automatically) is a product decision left for rollout.
- No second-person rule: the publisher can be the person who made the edits. The audit trail records who
  published. A "different reviewer" requirement can be added on top of `publish` later.
- Edit endpoints still respond as before. In reviewed mode an edit is saved but not enforced; the policy
  page shows this through the panel, but API, MCP and Lens edit responses do not say "draft" yet.
- Lens drafting, simulation and replay (#1335, #1916) are not part of this slice.
- Pre-existing, not changed here: `GET /guard/policies/sync` takes `workspace_id` from the query and does not
  check it against the caller's token workspace. Sync state is only recorded when they match.

## Rollout and rollback

- Deploying changes nothing for existing workspaces (direct mode). Hook clients start appearing in the client
  list after their next sync.
- To adopt: an admin or security user reviews and publishes version 1 from the policies page.
- Rollback of the deploy: `alembic downgrade 0180` drops both tables and the permission. Workspaces return to
  direct mode: the live tables (the latest saved draft, which may contain unpublished edits) take effect
  again. Review `GET /guard/policies/draft-diff` for reviewed workspaces before downgrading.
