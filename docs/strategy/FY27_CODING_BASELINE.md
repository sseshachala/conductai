# Current-main source-file size baseline

Snapshot: main at `4727b0f8fe1473cb471b4f3939bcc6d19e2434bc`, audited December 10, 2026 (America/Chicago). This supersedes the initial local-checkout snapshot at `859c3cd8`.

Tracked Python, JavaScript, TypeScript and Rust files under apps/packages/tools/scripts; classification of generated/third-party and remaining languages is pending.

Counted 2,208 source files; 102 exceed the 500-line target, including three above the 1,000-line maximum. Files between 501 and 1,000 lines are acceptable when cohesive; exceeding the target alone does not require a split.

This is existing debt, not an exemption for new/modified maintained source. Classify generated/third-party files, preserve historical migrations and split touched maintained modules safely. E01-S07 (#2684) owns classification, prioritization and CI enforcement; no file-size gate is installed by these documentation changes. See the [capability baseline and first delivery batch](FY27_BASELINE.md).

The table inventories files above the target, not 102 maximum-limit violations. The three candidates above the maximum are `scripts/generate-mental-model-images.mjs` (1,474), `scripts/stress_gateway.py` (1,042) and `tools/booster/booster/cli.py` (1,559). Classification remains pending.

| File | Physical lines |
| --- | ---: |
| `apps/api/alembic/versions/0001_baseline.py` | 870 |
| `apps/api/app/core/auth.py` | 682 |
| `apps/api/app/core/auth_cache.py` | 509 |
| `apps/api/app/core/config.py` | 527 |
| `apps/api/app/guard/audit.py` | 787 |
| `apps/api/app/guard/policy.py` | 670 |
| `apps/api/app/main.py` | 575 |
| `apps/api/app/modules/agent_identity/router.py` | 661 |
| `apps/api/app/modules/behavior/arg_anomaly.py` | 553 |
| `apps/api/app/modules/glens/routers/chat.py` | 665 |
| `apps/api/app/modules/guard/gateway_config.py` | 544 |
| `apps/api/app/modules/guard/gateway_helpers.py` | 621 |
| `apps/api/app/modules/guard/gateway_v2_stream.py` | 665 |
| `apps/api/app/modules/guard/knowledge.py` | 552 |
| `apps/api/app/modules/guard/mcp_impls.py` | 624 |
| `apps/api/app/modules/guard/projection_queue.py` | 508 |
| `apps/api/app/modules/guard/projection_retention.py` | 624 |
| `apps/api/app/modules/guard/routers/config.py` | 680 |
| `apps/api/app/modules/guard/routers/events_ingest.py` | 585 |
| `apps/api/app/modules/guard/routers/events_query.py` | 507 |
| `apps/api/app/modules/guard/routers/inbox.py` | 543 |
| `apps/api/app/modules/guard/routers/notifications.py` | 586 |
| `apps/api/app/modules/guard/routers/trial.py` | 672 |
| `apps/api/app/modules/guard/tools_anthropic_converter.py` | 663 |
| `apps/api/app/modules/guard/tools_stream_gate.py` | 678 |
| `apps/api/app/routers/env_vars.py` | 519 |
| `apps/api/app/routers/eval.py` | 541 |
| `apps/api/app/routers/gateway_profiles_v2.py` | 521 |
| `apps/api/app/routers/gateway_profiles_v2_helpers.py` | 593 |
| `apps/api/app/routers/governance.py` | 665 |
| `apps/api/app/routers/insights.py` | 544 |
| `apps/api/app/routers/okta_sync.py` | 532 |
| `apps/api/app/routers/playbooks.py` | 507 |
| `apps/api/app/routers/projects_core.py` | 585 |
| `apps/api/app/routers/runs.py` | 651 |
| `apps/api/app/routers/workflows_crud.py` | 614 |
| `apps/api/app/routers/workflows_validation.py` | 502 |
| `apps/api/app/runtime/accounting/reader.py` | 638 |
| `apps/api/app/runtime/accounting/shadow_writer.py` | 558 |
| `apps/api/app/runtime/adapters/gateway_profile.py` | 521 |
| `apps/api/app/runtime/attempt_coordinator.py` | 621 |
| `apps/api/app/runtime/dag_runner.py` | 697 |
| `apps/api/app/runtime/executor.py` | 550 |
| `apps/api/app/runtime/http_passthrough_transport.py` | 547 |
| `apps/api/app/runtime/integrations/github.py` | 542 |
| `apps/api/app/runtime/llm_client.py` | 546 |
| `apps/api/app/runtime/sandbox_session.py` | 522 |
| `apps/api/app/tools/registrations/lens/guard_core.py` | 559 |
| `apps/api/app/worker.py` | 526 |
| `apps/api/eval/runner.py` | 531 |
| `apps/api/eval/scorer.py` | 581 |
| `apps/api/tests/behavior/test_arg_anomaly.py` | 562 |
| `apps/api/tests/core/test_auth_cache.py` | 579 |
| `apps/api/tests/core/test_budget_ledger_multi_scope.py` | 540 |
| `apps/api/tests/guard/integration/conftest.py` | 507 |
| `apps/api/tests/guard/integration/test_completions_streaming.py` | 676 |
| `apps/api/tests/guard/test_attempt_coordinator.py` | 563 |
| `apps/api/tests/guard/test_gateway_profile_v2.py` | 527 |
| `apps/api/tests/guard/test_guard_inbox_postgres.py` | 548 |
| `apps/api/tests/guard/test_proxy_durable_audit_contract.py` | 572 |
| `apps/api/tests/guard/test_tools_stream_gate.py` | 544 |
| `apps/api/tests/integration/test_shadow_receipts_realdb.py` | 562 |
| `apps/api/tests/test_endpoint_matrix.py` | 532 |
| `apps/api/tests/test_guard_events_api.py` | 575 |
| `apps/api/tests/test_guard_policy_engine.py` | 626 |
| `apps/api/tests/test_llm_upstream_retry.py` | 685 |
| `apps/api/tests/test_sandbox_session.py` | 618 |
| `apps/api/tests/test_workflow_crud.py` | 574 |
| `apps/api/tests/test_z_executor_lifecycle.py` | 613 |
| `apps/web/e2e-production/security-support.ts` | 520 |
| `apps/web/e2e-production/security.spec.ts` | 550 |
| `apps/web/src/app/(app)/dashboard/page.tsx` | 570 |
| `apps/web/src/app/(app)/integrations/page.tsx` | 675 |
| `apps/web/src/app/(app)/logs/observability/page.tsx` | 556 |
| `apps/web/src/app/(app)/packs/page.tsx` | 571 |
| `apps/web/src/app/(app)/projects/[id]/page.tsx` | 552 |
| `apps/web/src/app/(app)/theguard/policies/_components/shared.tsx` | 533 |
| `apps/web/src/app/(app)/theguard/policies/new/page.tsx` | 526 |
| `apps/web/src/app/(app)/theguard/policies/page.tsx` | 605 |
| `apps/web/src/app/(app)/workflows/page.tsx` | 627 |
| `apps/web/src/app/(marketing)/docs/_sections/GuardSetupSections.tsx` | 509 |
| `apps/web/src/app/(marketing)/eval/[slug]/page.tsx` | 644 |
| `apps/web/src/app/(marketing)/page.tsx` | 619 |
| `apps/web/src/app/(marketing)/team-os/page.tsx` | 606 |
| `apps/web/src/app/(marketing)/tools/page.tsx` | 567 |
| `apps/web/src/components/app-shell/useAppShellState.ts` | 554 |
| `apps/web/src/components/glens/GLensChatPage.tsx` | 585 |
| `apps/web/src/components/glens/GlensDashboard.tsx` | 591 |
| `apps/web/src/components/glens/GlensPageBubble.tsx` | 543 |
| `apps/web/src/components/settings/EnvironmentsManager.tsx` | 691 |
| `apps/web/src/lib/config-schemas.ts` | 587 |
| `packages/conduct-cli/src/conduct_cli/commands/sessions.py` | 604 |
| `packages/conduct-cli/src/conduct_cli/guard_commands/setup.py` | 602 |
| `packages/conduct-cli/src/conduct_cli/hooks/base.py` | 616 |
| `packages/conduct-cli/src/conduct_cli/hooks/pretooluse.py` | 651 |
| `packages/conduct-cli/src/conduct_cli/paxel/__main__.py` | 606 |
| `packages/conduct-cli/tests/test_advisory_and_hook.py` | 580 |
| `packages/conduct-cli/tests/test_switch.py` | 505 |
| `packages/conduct-litellm-guard/src/conduct_litellm_guard/guardrail.py` | 568 |
| `scripts/generate-mental-model-images.mjs` | 1474 |
| `scripts/stress_gateway.py` | 1042 |
| `tools/booster/booster/cli.py` | 1559 |
