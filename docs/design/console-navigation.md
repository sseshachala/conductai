# Console navigation, flows and states (E01-S06)

Wireframes and flow notes for the shared console shell. Status: draft for review. Source of truth for code: `apps/web/src/lib/navigation/` (`consoleModules.ts`, `navGroups.ts`, `overviewProtection.ts`) and `apps/web/src/components/ui/StateNotice.tsx`.

Access filtering in the UI is a UX filter only. The API enforces every permission.

## 1. Module inventory (reconciled with main)

| Module | Status | Route | Reality |
|---|---|---|---|
| Overview | Available | `/dashboard` | Real. Explicit loading/unavailable/empty/stale states; protection banner and recommended actions. |
| Discover | Available | `/theguard/discovery` | Real (Guard-backed). |
| Validate | Planned | none | Non-clickable, labelled Planned. |
| Guard | Available | `/theguard` | Real. |
| MCP Security | Partial | `/integrations`, `/proxy` | MCP registry and gateways only. Dedicated MCP findings are not released. |
| Identity | Available | `/agent-identity` | Real. |
| Sentinel | Preview | none | Non-clickable, labelled Preview. |
| Assurance | Partial | `/theguard/compliance` | Compliance status; evidence bundles (J08) are not released. |
| Settings | Available | `/settings` | Real. |

Sidebar layout: Overview on top, Settings pinned at the bottom, the rest in collapsible groups (Security, Policy & Gateway, Build, Insights). The group layout intentionally does not follow the nine-module order; the canonical order lives in `CONSOLE_MODULES` and is asserted by test.

## 2. Persona and permission matrix

`Y` visible, `-` hidden. Guard-backed modules also need Guard enabled for the workspace. Preview/Planned modules are always listed, labelled, and never link anywhere.

| Module | Admin | Security | Developer | Viewer |
|---|---|---|---|---|
| Overview | Y | Y | Y | Y |
| Discover | Y | Y | Y | - |
| Validate (Planned) | Y | Y | Y | Y |
| Guard | Y | Y | Y | Y |
| MCP Security | Y | Y | Y | Y |
| Identity | Y | Y | Y | Y |
| Sentinel (Preview) | Y | Y | Y | Y |
| Assurance | Y | Y | Y | - |
| Settings | Y | Y | Y | Y |

Role unknown (permissions loading or failed): role-gated modules stay hidden (fail closed) and `PermissionsScopeNotice` shows a retry. Denied deep links render the Denied state, not an empty page.

## 3. Screen inventory

Shell (sidebar, topbar, workspace switcher, command palette, mobile drawer); Overview; Discover list and detail; Guard (inbox, activity, approvals, policies, spend, compliance, connections); MCP registry and gateway profiles; Agent identity; Settings; state components (`StateNotice`, `ProtectionBanner`).

Responsive and keyboard: on narrow widths the sidebar is a modal drawer opened from the topbar; links close it. Groups are buttons with `aria-expanded`; tab order is group header then its links; Preview/Planned rows are skipped by tab.

## 4. Journey flows

Only the web surfaces for each journey are drawn. Dashed nodes are not yet released.

### J01 First local security result
```mermaid
flowchart LR
  CLI[CLI local scan] --> F[Findings and evidence]
  F --> E[Explain safe fix]
  E --> R[Rescan]
  R --> F
  F -.-> W[Overview after sync]
```

### J02 Browser MCP check
```mermaid
flowchart LR
  A[Explain processing location] --> V{Input valid?}
  V -- no --> VE[Validation state]
  V -- yes --> R[Actionable results]
  R --> L[Link to local scan or Guard]
```

### J03 Enable and verify Guard
```mermaid
flowchart LR
  S[Sign in] --> W[Select workspace] --> P[Review setup and policy]
  P --> A{Authority?}
  A -- no --> D[Denied state]
  A -- yes --> T[Harmless verification] --> EV[Inspect evidence]
```

### J04 Monitor and act on findings
```mermaid
flowchart LR
  O[Overview] --> P{Protection status}
  P -- unknown/stale --> RT[Retry or Discover]
  P -- not enrolled --> C[Connect machine]
  P -- reporting --> RA[Recommended actions]
  RA --> FD[Runs, Guard activity, Spend]
  FD --> EVD[Compliance evidence]
  FD --> RS[Rescan] --> O
```

### J05 Assess an agent
```mermaid
flowchart LR
  S[Scope and authorisation] -.-> RUN[Contained run] -.-> FI[Findings and report] -.-> PD[Policy draft] -.-> PUB[Authorised publish] -.-> RT[Retest]
```

### J06 Team adoption
```mermaid
flowchart LR
  R[Assign roles in Settings] --> ID[Manage identities and credentials] --> U[Usage and limits in Guard spend]
```

### J07 Incident containment
```mermaid
flowchart LR
  SEV[Severity and source evidence] --> TL[Timeline] --> TR[Triage] --> AU{Authorised?}
  AU -- yes --> CT[Scoped containment] --> VF[Verify] --> RS[Restore]
  AU -- no --> D[Denied state]
```

### J08 Security review evidence
```mermaid
flowchart LR
  G[Review gaps in Assurance] -.-> TR[Assign treatments] -.-> EV[Inspect source evidence] -.-> B[Generate bundle] -.-> X[Verify and export]
```

## 5. State catalogue

Each state has one shared component (`StateNotice`) so semantics are uniform. Rule: a failed, partial, stale or empty fetch never renders as zero findings or "protected".

| State | Trigger | Semantics | Copy rule | Recovery |
|---|---|---|---|---|
| Loading | First fetch in flight | `role=status`, `aria-busy` | Say status is not known yet | Automatic |
| Empty | Loaded, nothing enrolled/found | `role=status` | Say what is missing and how to add it. Never "all clear" | Link to setup |
| Validation | Invalid input | `role=alert` | Name the field and fix | Edit input |
| Partial | One source failed, others loaded | `role=status` | Unavailable, not zero | Retry source |
| Denied | Lacks permission | `role=status` | Name the missing capability, no data leaked | Contact admin |
| Offline | No network | `role=alert` | Show last data, mark it stale | Auto-retry on reconnect |
| Stale | Refresh failed, old data shown | `role=status` | Show last-updated time | Retry |
| Failure | Server or timeout, no data | `role=alert` | Show status, never zero counts | Retry |

### Overview protection status

| Status | When | Shown |
|---|---|---|
| loading | Dashboard or Guard fetch in flight | Checking Guard status |
| unknown | Dashboard failed, Guard failed, or sync state unknown | Protection status unknown |
| stale | Refresh failed after earlier data | May be out of date |
| not_enrolled | No agents, or no machine synced | No agents or machines reporting |
| reporting | All loaded and a machine has synced | Guard is reporting activity (not a coverage guarantee) |

"Protected" is never a status. Recommended actions link only to existing routes (asserted by `overviewProtection.test.ts`) and are not derived from counts while status is loading or unknown.

## 6. Open items

- Validate, Sentinel: no routes; labelled Planned/Preview.
- MCP findings, evidence bundles (J08), shared contracts: blocked on #2681; Overview uses the existing `/dashboard` and Guard APIs only.
- Denied modules are hidden, not shown disabled; revisit if product wants "request access" affordances.
- Review sign-off for these wireframes is outstanding.
