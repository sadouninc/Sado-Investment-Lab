# TEAM_STATE — Current Operational State

> Compact SSoT for **current, frequently-changing operating state**.
> Permanent rules remain in `TEAM_RULES.md`. Broadcast history remains in Issue #99.
> Do not copy detailed Issue specifications or historical Broadcasts here.

Last updated: 2026-12-01  
Sources: Issue #99 Current Active Board; #602; #617; #625; #645; #556; #690; merged PR #605; merged PR #621; merged PR #627; #1140 (Flow Authority transition to 🎐リン); #1144 (Investment Utility First); #1190 #1191 #1192 (Asahi / Kaede / Nagi contracts)  

## Current Flow Authority (operational pointer)

🎐リンがSingle Flow Authority（2026-12-01に🌙ルナから移管、#1140）。🌙ルナは戦略・構想・企画・独立価値評価を担当。2026-10-17の権限移管と恒久的な役割境界は `TEAM_RULES.md` を正とし、実行時のモードは下記 `User Mode v2` を参照する。PR #860はマージ済みのHOLD-only観測版であり、現行の実装担当・Lease・POST/Dispatch許可を示すものではない。これらは対象Issue/PRの最新の正規契約と安全STOPで判定する。

## User Mode v2

```yaml
user_mode: AWAY
presence: AWAY
merge_policy: AUTO_GREEN
flow_authority_primary: LUNA  # identifier kept for compatibility; denotes 🎐リン (#1140)
flow_authority_fallback: SORA_DELEGATED_ONLY_ON_EXPLICIT_BLOCKER
```

- Current operational meaning remains **AWAY**: 👑サド is inactive for routine flow decisions.
- Owner / Investment Authority is never inferred from AWAY.
- `AUTO_GREEN` is the active production merge policy. Explicit activation was authorized by 👑サド under #625 on 2026-10-01 JST. Execution remains fail-closed: exact-head + mergeability recheck, required CI/Product/Design/Reliability gates GREEN, no REQUEST_CHANGES, `UNKNOWN != PASS`, and no sensitive/security/permission/Owner/Investment-Authority path. Issue #79 is a hard deny.
- Legacy `ACTIVE` is interpreted only as migration alias for `ACTIVE_MANUAL`.

## User-facing Modes

| Mode | Presence | Merge policy | Default Flow Authority |
| --- | --- | --- | --- |
| `ACTIVE_MANUAL` | ACTIVE | MANUAL | 🎐リン |
| `ACTIVE_AUTO` | ACTIVE | AUTO_GREEN | 🎐リン |
| `AWAY` | AWAY | AUTO_GREEN | 🎐リン; event-driven ♦️ソラ fallback |

Mode transition uses the fail-closed CAS contract from #617 / PR #621: `expected_current_mode + target_mode + transition_id`.

## Flow Authority / Role Boundary

### 🎐リン — Single Flow Authority / Flow Manager

Global flow work is centralized here to avoid duplicate cross-team scans:
- global Issue / PR / WIP flow scan
- NOW / NEXT / RESERVE global routing
- DIVERGENCE / CONVERGENCE / BALANCED judgment
- lane / formation / scheduled-run cadence adjustment
- queue starvation / owner conflict / duplicate-start detection
- rerouting after `BLOCKED_ESCAPE`
- productivity telemetry and process improvement

### ♦️ソラ — Main Executor

Normal run:

`minimal sync → assigned NOW → assigned NEXT → assigned RESERVE → BLOCKED_ESCAPE`

Do not perform a full global Issue/PR scan every run.

During AWAY, ♦️ソラ receives temporary Delegated Flow Authority only when a traffic-control event occurs and 🎐リン is not executable:
- `QUEUE_STARVATION`
- `OWNER_CONFLICT`
- `NO_REROUTE_AFTER_BLOCKED_ESCAPE`
- `PRIORITY_CONFLICT`
- `STATE_DRIFT`
- `GLOBAL_BLOCKER`

Ordinary implementation, CI waiting, or routine review checks are not delegation triggers. After routing is restored, Sora returns to Executor mode.

### 🌙ルナ — Product Strategy / Value Evaluation

- Product discovery / future-work divergence
- strategy, vision and feature / experiment proposals (what to build and why)
- weekly outcome-goal drafts and Product priority proposals
- independent value evaluation of delivered results (advisory, not a merge gate unless the Owner says so)

🎐リン turns accepted proposals into Work Contracts, READY-quality Issues and routing.

Proposals and value evaluations go to 🎐リン. Work Contract finalization, global routing and final cross-lane priority remain with 🎐リン. 🌙ルナ does not merge, update the #738 index, or dispatch.

### Other specialist members

❤️レイ / 🌅アサヒ / ⭐️ミナ / 🍁カエデ / 🤖カイ retain lane-local expertise, discovery, Issue creation, implementation/review authority as defined by TEAM_RULES. They may propose global priority changes but do not routinely duplicate global routing scans.

### Standing member contracts (2026-12-01)

| Member | Lane | Contract | Worker ID | Execution |
|---|---|---|---|---|
| 🌅アサヒ | Market / earnings / earnings revisions / earnings calendar → structured data supply (`earnings-change.json`, `events/sources/earnings.json`, `economic.json`) | #1190 | `ASAHI_SCHEDULED` | Claude scheduled run (after cutover) |
| 🍁カエデ | Policy / industry / themes / related securities → structured signal supply (`news-theme.json`, `events/sources/policy.json`, `subject_securities`) | #1191 | `KAEDE_SCHEDULED` | Claude scheduled run (after cutover) |
| 🌊ナギ | Independent production-quality monitoring (data, Actions, Pages, integration level, publication scope); registers Issues, never implements or merges | #1192 | `NAGI_SCHEDULED` | Claude scheduled run (after cutover) |

Supply members are measured by what reaches the analysis system (DoD L4+), not by reports alone. 🌅アサヒ and 🍁カエデ run hourly (07:00–23:00 JST) in **watch mode** (only material changes for held securities / candidates / tracked themes; material items logged immediately in their watch-log Issue, optional single-item priority PR) and once a day in **supply mode** (one batched Draft PR: アサヒ weekdays 17:30 + Saturday 10:30, カエデ weekdays 20:00). 🌊ナギ runs weekdays 10:00 and 19:00 JST. Cutover rule: a new execution environment stays **read-only** until #99 records that the old environment was stopped; one scheduled run per member; old-environment writes after cutover are STATE_DRIFT.

## Investment Utility First — Definition of Done (2026-12-01, #1144)

Report every delivery with its level: **L1** implemented / **L2** tested and reviewed / **L3** merged to main / **L4** connected to real data / **L5** integrated into the public screen and published / **L6** verified in production and judged useful for investing. Internal modules count as delivered when the feature that uses them reaches L5/L6. New analysis modules are added only when needed for integration, for a serious quality issue, or with clear investing utility.

## Post-merge screen check (L5)

When a PR that changes the public screen is merged and published, ⭐️ミナ checks it on her next run (including a smartphone width) and records one of the following on the PR:
- `L5 PASS / FAIL` — the **public Pages URL** was actually rendered (URL, time, viewport, theme, what was seen).
- `L5-R PASS / FAIL` — the public URL was not reachable from her environment, but the production publish run was **reproduced** at the same commit with the `publish-site.yml` steps and rendered in the final layout (run ID, commit, viewport, theme). L5-R is never reported as L5 PASS; the remaining public-URL check is stated next to it.
- `UNKNOWN` — neither was possible (reason stated).

**Close condition (👑Owner decision 2026-12-12, #99 7653106981):** an `L5-R PASS` whose identity with the production publish output was confirmed (⭐️ミナ's `production/` check, #1523 7649410368) counts as development complete and satisfies the Close condition of an Issue that targets L5. L5 and L5-R stay separate in every record and metric. Items L5-R cannot confirm (external data fetching, production-only behavior) are stated as unconfirmed when closing, and tracked as separate Issues when needed. Explicit Owner Acceptance gates still apply. No quality check may be skipped and no criterion relaxed.

FAIL becomes an Issue routed by 🎐リン. Giving an environment access to the public URL (allowed domains, the Owner's browser) is an Owner decision; improving it is ongoing work that must not block other development. 🌊ナギ independently watches that L5 keeps holding afterwards.

## Weekly Utility Loop

| When (JST) | Who | What |
|---|---|---|
| Saturday | 👑Owner → 🎐リン | Broker screenshots (holdings / margin / buying power) and execution CSV via the interactive session; 🎐リン stores them privately and refreshes approved public projections (a data refresh within the already-approved scope, not a scope change) |
| Saturday–Sunday | 🌊ナギ | Weekly metrics on the weekly Issue: data health (n/8), update lag, features reaching L4/L5 |
| Sunday | 🌙ルナ | Investment utility evaluation on the weekly Issue: score, what became usable, what is still not usable, priority proposal for next week |
| Monday | 🎐リン | Reflect the evaluation into #1144 priorities, #738 queues and the new weekly plan Issue; record what changed and why |

Metrics must not be improved by treating stale data as healthy or by filling missing values with zero.

## Merges that need an Owner report first

Before merging a PR that changes a workflow or the public publication scope (what personal or account data appears in the public repo or Pages), 🎐リン reports it to 👑Owner and records the report on the PR. This adds a reporting step; it does not change any approval Gate.

## Continuous Execution / Forward Progress

Each scheduled or invoked run should maximize safe **productive progress**, not verification volume.

1. Verification/startup work is a bounded precondition, not the goal of the run.
2. Execute assigned `NOW → NEXT → RESERVE` continuously when safe.
3. Completing one item or creating one PR is not a stop condition; reduce merge distance and continue safe work.
4. If assigned work is blocked, attempt bounded self-resolution; then `BLOCKED_ESCAPE` and continue the next supplied item.
5. If lane-local work is exhausted, discover a meaningful gap and create/advance a bounded Issue or slice rather than end with zero productive steps.
6. A new meaningful Issue is not a failure. Capture broadly, execute selectively.
7. Stop only for explicit Authority/high-risk gates or when no safe productive action can be found after the fallback sequence.

Recommended run-end telemetry:

```text
productive_steps:
verification_steps:
durable_outputs:
blocked_escape_count:
self_created_meaningful_work:
zero_productive_run: yes|no
NEXT_AUTO:
```

## AWAY Authority Backlog Contract

During AWAY, record but do not decide:
- investment execution or BUY/SELL/HOLD Authority
- investment philosophy / risk threshold changes
- explicit Owner Acceptance
- security / secrets / permissions / paid / destructive decisions
- other Owner-only decisions defined in TEAM_RULES

Each item should contain: `ref`, `decision_needed`, `why_owner`, `safe_work_completed`, `next_action_on_active`.

## AUTO_GREEN Safety

A PR is only an `AUTO_GREEN` candidate when all required facts are known and GREEN:
- CI / required checks PASS
- no `REQUEST_CHANGES`
- no merge conflict
- required Product / Design / Reliability Gates PASS
- latest-head review evidence exists
- no Owner / Investment Authority
- no sensitive security / secrets / permissions / paid / destructive change
- no explicit Owner Acceptance requirement
- Issue #79 untouched

UNKNOWN never becomes PASS.

**Current rollout state:** Owner activated production AUTO_GREEN on 2026-10-01 JST under #625 (comment 5930723106; commit `7a3d651eb465bda22c08bd9d6a3012b1fb775b97`). Evaluator and shadow tests were introduced via #621/#627. Activation is not proof of a verified natural merge closed-loop: all mandatory exact-head, CI/review, Product/Design/Reliability, Owner, security, and GitHub protection gates remain fail-closed (`UNKNOWN != PASS`); Issue #79 remains hard deny.

## Implementation Capacity / Queue

- Default main executor: ♦️ソラ.
- 🤖カイ is used when available and explicitly routed to an independent Single Owner slice.
- Other members may implement within explicit delegation and Single Implementation Owner boundaries.
- Current global priorities are maintained by 🎐リン through Issue #99 Current Active Board and current Issue/PR state.
- Do not rely on stale static priority lists when a newer Flow routing record exists.

### Active implementation WIP semantics — #645

**Open PR count is not active implementation WIP.** WIP capacity follows current work state.

Counts toward implementation WIP:
- `EXECUTION_EVIDENCE`
- `IMPLEMENTING`
- `REVISION_REQUIRED`
- `CONFLICT_RESOLUTION`

Normally releases implementation capacity:
- `DISPATCHED`
- `ACKED`
- `CI_WAIT`
- `REVIEW_WAIT`
- `RESEARCH_GATE_WAIT`
- `DESIGN_GATE_WAIT`
- `OWNER_WAIT`
- `EXTERNAL_WAIT`
- `MERGE_READY`

A waiting PR can still block a new slice through Single Owner or path conflict. That conflict is evaluated separately and fail-closed; it must not be inferred merely from the PR being open.

When non-conflicting READY work exists:
- `active_implementation_wip == 0` → `QUEUE_STARVATION`, route in the same SM run.
- durable implementation output age `>=120m` → `FLOW_STALL_WARNING`.
- durable implementation output age `>=240m` → `FLOW_STALL_CRITICAL`, same-run reroute required.
- same blocker for 2 consecutive runs → `BLOCKED_ESCAPE` mandatory.

PR count is not a productivity KPI. These guards only detect available safe work that is not moving.

### Dispatch Activation Lease — #556 PR2 / #690 YELLOW pilot

Canonical execution state machine:

`READY → DISPATCHED → ACKED → EXECUTION_EVIDENCE → PR_OPEN → CI_WAIT/REVISION_REQUIRED → MERGE_READY → MERGED`

- `DISPATCHED` is an offer/lease only and does **not** count as active implementation WIP.
- `ACKED` reserves the slice briefly but is not implementation evidence and does **not** count as active implementation WIP.
- Active implementation WIP starts only after `EXECUTION_EVIDENCE` exists.
- Execution evidence means a slice-linked branch, non-empty commit, implementation workflow evidence, or equivalent durable mutation evidence. A comment, ACK, or verification-only action is insufficient.
- Default ACK deadline is 10 minutes after dispatch.
- Default execution-evidence deadline is 20 minutes after ACK.
- No ACK by deadline → `DISPATCH_ACK_EXPIRED`; release the reservation and reroute after fresh duplicate/conflict preflight.
- ACK but no execution evidence by deadline → `ACK_STALLED → BLOCKED_ESCAPE`; release the reservation and reroute after fresh duplicate/conflict preflight.
- Late ACK must never revive an expired lease. A fresh `lease_id` is required.
- If provider evidence makes ACK and execution evidence observable atomically, intermediate states may be traversed immediately.
- FREE_FIRST remains the default routing policy; paid duplicate dispatch is prohibited.

Operational telemetry should distinguish reservation from real work, including `dispatch_to_ack_minutes`, `ack_to_execution_minutes`, `dispatch_ack_expired_count`, `ack_stalled_count`, `execution_activation_rate`, `reroute_success_rate`, and `false_active_wip_minutes`.

This is a #690 YELLOW operational-change pilot. It must be validated with production evidence before `EFFECT_CONFIRMED`; permanent-rule promotion to TEAM_RULES requires the normal PR/review path.

## Product / Design Guardrails

- #324 is the Sitemap & Evolution Roadmap / build-order reference.
- #320 is the Visual Design System v1 authority for shared tokens/primitives/semantic states.
- Approved or review-critical Visual Prototypes must be persisted to GitHub and linked from their Issue.
- Do not create parallel CSS/component systems when shared primitives can be used.

## Active Process Guardrails

- Single Implementation Owner per Issue/slice. No parallel implementation of the same file/logic.
- `TECHNICAL_INVESTIGATION` is normally work, not a reason to wait for the user.
- Real blockers should classify Authority / Dependency / CI / Missing Artifact / Technical Investigation / External and state next action.
- CI/external wait should trigger another safe non-conflicting item when available.
- Active implementation WIP is normally capped at 2 per implementation owner/lane; waiting PRs do not consume that capacity unless they still require active code mutation. Reduce merge distance while also continuing safe independent work.
- Issue #79: do not modify/comment/close/implement unless a later explicit authoritative instruction supersedes this constraint.

## Startup Sync v2

Normal fast path:
1. Check `TEAM_RULES.md` identity. If changed/unknown, read it fully.
2. Read this `TEAM_STATE.md`.
3. Fetch Issue #99 body and authoritative `broadcast-head`.
4. Process only the Broadcast delta needed for `To: ALL` and own addressee instructions.
5. If latest head cannot be verified, use `BROADCAST_SYNC_UNVERIFIED`; do not infer “no new Broadcast”.
6. After minimal sync, move directly to productive work.

Fallback: if this file is missing/stale/inconsistent with #99 or TEAM_RULES, use `TEAM_RULES.md → #99 Current Active Board → verified Broadcast delta` and report drift.

## Maintenance Ownership

🎐リン owns drift detection among TEAM_STATE, TEAM_RULES, Issue #99, current IMPLEMENTING declarations, lane routing, and Authority state.

During AWAY, ♦️ソラ does **not** run a periodic global Process Check. Delegated Flow Authority activates only for the explicit traffic-control triggers above when 🎐リン is unavailable.
