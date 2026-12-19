# Weekly operating cadence

How Conduct is planned, verified, released and measured each week (#2684). Commercial planning material (pricing,
targets, customer detail) is kept in the private strategy workspace, not in this repository.

## Ownership

| Area | Accountable owner | Notes |
|---|---|---|
| Product and roadmap | Sudhi | FY27 initiative #2668 and its epics |
| Core platform (API, gateway, worker, web) | Sudhi | Engineering agents work under the rules in `AGENTS.md` |
| Security and policy | Sudhi | Security requirements: [security-baseline.md](security-baseline.md) |
| Growth and metrics | Sudhi | Adoption metrics: [adoption-metrics.md](adoption-metrics.md), evidence tracked in #2682 |

Capacity is a single accountable owner directing coding agents. Every merge, release, production change and policy
publish needs that owner's explicit approval. Policy publishing additionally requires a human publisher.

## Weekly rhythm

| When | Activity | Inputs | Output |
|---|---|---|---|
| Monday | Planning | Open FY27 stories, last week's metrics, incidents | Stories picked for the week, owner noted on each |
| Monday 07:00 UTC | Load baseline (`load-baseline.yml`) | Production-like load | Throughput and latency trend; compare with [performance-baseline.md](../architecture/performance-baseline.md) |
| Every PR | Integration and security gates | See below | Green CI before merge |
| Daily | Nightly matrix (`nightly.yml`), production security canary (`production-security-canary.yml`), hourly gateway smoke (`smoke-gateway.yml`) | Main and production | Regressions found within a day |
| On merge | Release | Merged main | API, gateway and worker roll out automatically; CLI releases on a `cli/v*` tag (`publish-cli.yml`) |
| Friday | Metric review | Adoption metrics page, `decision_ms`, incidents | Story closure comments; follow-ups filed |

## Per-PR gates

Required on `main`: **Source size (changed files)**. Every other check also runs on each PR and is expected to be green before merge:

- API lint, migrations and tests; web typecheck and lint.
- Signed-off-by trailer (DCO). Every commit is signed off, and there are no force-pushes.
- Bandit SAST, CodeQL, GitGuardian secret scanning, pip-audit, npm audit, license scans, container security.
- Guard latency benchmark (`guard-latency.yml`) when guard paths change.
- Source quality warnings: constants, configuration and log-redaction rules (`tools/source-quality/`).

Schema changes ship with a hand-written paired migration. CI's drift test blocks merges that are missing one.

## Release and rollback

- **Services.** A merge to `main` rolls the API, gateway and worker. The API and gateway apply migrations on boot under a
  cluster lock that waits up to 10 minutes, so only one instance migrates at a time.
- **Verification after release.** Check the deploy status for the merge commit, run the live check named in the story
  (a real client request, a policy decision or the UI), and watch the canary and gateway smoke runs.
- **Rollback.** Roll the service back to the previous deploy in the hosting dashboard, or revert the PR and merge the
  revert. Migrations are written to be additive, so code can roll back without a down-migration. A destructive
  migration needs a written rollback note in its PR.
- **CLI.** Publish a new patch tag; a published version is never moved. Users upgrade and run `conduct guard sync`.
- **Rollback exercise.** Once a quarter, roll one service back to its previous deploy and forward again, and record
  the time taken in the release notes.

## Incident handling

Runbooks live in [`docs/runbooks/`](../runbooks/) and [ConductGuard RUNBOOK](../modules/conductguard/RUNBOOK.md).
Production incidents get a story or issue that links the fix PR and the verification evidence.

## Story closure

A story closes when its code is merged, CI is green and the behaviour has been verified with a real client. Its
completion comment lists the PRs, release, acceptance status, limitations and deferred scope, and names the owner.
Customer-outcome metrics go in #2682 rather than on each story.
