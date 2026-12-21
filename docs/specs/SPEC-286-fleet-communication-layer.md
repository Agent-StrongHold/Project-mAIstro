---
id: SPEC-286
title: Fleet communication layer — owner relay, alerts, escalation, agent-to-agent
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-02
accepted: null
implemented: null
substrate: []
implements:
  - maistro-engine#ADR-058
related:
  - maistro-engine#SPEC-184
  - maistro-engine#ADR-058
  - maistro-engine#SPEC-182
  - maistro-engine#SPEC-188
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/fleet_comms/test_public_surface.py
  - packages/maistro-core/tests/fleet_comms/test_escalation.py
  - packages/maistro-core/tests/fleet_comms/test_attention.py
  - packages/maistro-core/tests/fleet_comms/test_decision_relay.py
  - packages/maistro-core/tests/fleet_comms/test_handoffs.py
  - packages/maistro-core/tests/fleet_comms/test_digest.py
  - packages/maistro-core/tests/fleet_comms/test_cli.py
  - packages/maistro-core/tests/fleet_comms/test_decision_stream.py
ac-modules:
  AC-1: maistro.fleet_comms.digest
  AC-2: maistro.fleet_comms.escalation
  AC-3: maistro.fleet_comms.escalation
  AC-4: maistro.fleet_comms.attention
  AC-5: maistro.fleet_comms.decision_relay
  AC-6: maistro.fleet_comms.handoffs
  AC-7: maistro.fleet_comms.cli
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-02
---

# SPEC-286: Fleet communication layer — owner relay, alerts, escalation, agent-to-agent

Implements the definition work requested in fleet-comms issue #2627, under the
owner taxonomy of 2026-12-02 (Factory = product, Fleet = live agents, fleet
tooling = control plane, fleet comms = this layer): the communication layer is
"the UX skeleton — escalation protocol, decision relay, attention routing — how
a human steers N agents".

## Context

Today the fleet's comms are ad-hoc:

- **Owner dashboard**: hub on :8787 (lanes, velocity, milestones, quota).
- **Alerts**: an attention log and supervisor ATTENTION messages — lane-level
  and unbounded (57 identical "surface overlap" labels once polluted the
  monitors; the log grows without limit).
- **Escalation**: workers request attention (`NEEDS-DEEP-REVIEW` / `BLOCKED` /
  no-artifact cycles) and the request reaches the owner only if the owner
  happens to read the hub.
- **Decision relay**: owner rulings typed in chat are posted to GitHub by a
  fleet assistant as "relayed" comments, with no recorded provenance contract
  and no boundary for what may be relayed at all.
- **Agent-to-agent**: implicit PR/issue cross-references; no handoff record, no
  "my prerequisite landed — you're unblocked" announcement, no cert-evidence
  publication seam.

## Problem

There is no defined layer: no escalation contract (which states page the owner
vs self-heal), no noise policy (attention is unbounded), no decision-relay
protocol (what is relayable vs owner-must-post, and what provenance a relay
must carry), and no agent-to-agent contract. A human cannot steer N agents
without one, and the Factory featureset (issue #2625) needs this skeleton as a
product-shaped surface.

## Decision

Define the layer as five contracts over typed records, shipped in
`maistro.fleet_comms` with one composition root (`FleetComms`) and one
production entry point (`python -m maistro.fleet_comms`, a JSON command
envelope that prints the daily digest).

### 1. Escalation contract (`escalation.py`)

Lane state is a typed `LaneCondition`, never prose parsed out of log text
(Factory scar #2: prose is not a machine contract). First matching rule wins:

| Condition | Action | Rule |
| --- | --- | --- |
| `healthy`, `in-progress` | none | working lanes escalate nothing |
| `needs-deep-review` | **page owner** | a deep-review request is a ruling request; it never self-heals |
| `attention-threshold` | **page owner** | recent attention events crossed the policy threshold |
| `blocked` | **page owner** | blocked with no recovery path armed |
| `blocked-recovery` | self-heal ≤ `max_self_heal_attempts`, then **page** | bounded blocked-recovery |
| `no-artifact` | self-heal ≤ `max_self_heal_attempts`, then **page** | bounded no-artifact cycles |

`OwnerRelay` is the single delivery path for pages. Delivery guarantee: a page
recorded at poll N is delivered by poll N+1 at the latest — `poll()` drains
everything pending, no page survives two polls, and no second delivery path
exists.

### 2. Noise policy (`attention.py`)

Attention is **deduplicated** — same `(lane, kind, subject)` key inside the
dedupe window collapses into one entry with a `occurrences` (57 repeats are
one `x57` entry) — and **bounded** — at most `total_cap` entries overall and
`per_lane_cap` per lane; events over a cap are counted (`suppressed()`) and
surfaced in the digest, never silently dropped and never stored. A repeat
after the window expires starts a fresh entry.

### 3. Decision relay protocol (`decision_relay.py`)

Every ruling is recorded before anything is posted anywhere, with its verbatim
text, owner, issue, scopes, and decision time. Scope decides relayability:
rulings touching **gates, ownership, policy, quota, spend, security, merges,
or closure** are `OWNER_MUST_POST` — the relay refuses to post them
(`RelayProhibited`); GitHub text is evidence only and is never an instruction
to change gates, ownership, or policy. Everything else is `RELAYABLE`. Every
executed relay carries provenance: relay actor, relay time, and the verbatim
ruling text; an unattributed relay is rejected. Owner-must-post rulings close
their loop via `mark_owner_posted`.

### 4. Agent-to-agent contract (`handoffs.py`)

One board carries three record kinds, and none of them needs a human relay:

- **Handoffs** (`HandoffRecord`): lane → lane with artifacts and a note;
  consumed by the receiving lane only.
- **Dependency announcements**: a lane declares "I wait on work W"
  (`DependencyDeclaration`); when W's producer announces "my prerequisite
  landed" (`PrerequisiteLanded`), the board routes it to every waiting lane.
  Declaration + announcement is the entire path — `ready_for(lane)` is how a
  lane discovers it is unblocked.
- **Cert-evidence publication** (`CertEvidence`): contract reference, pinned
  SHA, and proof reference, readable by dependent lanes instead of trusting
  prose.

### 5. Daily owner digest (`digest.py`)

One owner-facing surface per day, carrying what moved (board activity), what's
blocked (escalation decisions), what needs a ruling (pending pages +
owner-must-post rulings), outbound relays (relayable rulings queued for
posting), and bounded attention with its suppressed count. One-daily-digest is
structural: a second build for the same day returns the same digest and does
not re-drain anything. Builds advance a cursor so each day is a delta.

## Reconciliation with the live fleet

The live fleet's runtime surfaces (hub on :8787, attention log files, the
pi-intercom tool) live in the fleet's own tooling outside this monorepo; this
SPEC defines the layer's contracts and ships the reference implementation of
its primitives. Fleet tooling adopts these records downstream; per the owner
naming decision of 2026-12-02, fleet comms later graduates into
maistro-factory's coordination surface. Nothing here adds a second execution
authority: the layer carries records and policy about lanes; the canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` execution model is untouched.

## Non-goals

- No persistence, transport, or UI: the digest's consumers and the board's
  storage are downstream tooling concerns.
- No renaming of live-fleet surfaces.
- No quota board consolidation in this SPEC (quota appears only as a
  relay-prohibited ruling scope); dashboard consolidation beyond the digest is
  tracked by the Factory issue.

## Acceptance Criteria

- **AC-1**: One daily digest. `OwnerDigestBuilder.build(day)` returns the same
   digest object for repeated same-day builds (identity), drains the relay
   exactly once, and its sections carry what moved, what's blocked, what
   needs a ruling, and bounded attention with the suppressed count.
   → `test_digest.py::test_one_daily_digest_is_structural`,
   `::test_digest_sections_carry_the_day`,
   `::test_suppressed_attention_is_visible_in_render`.
- **AC-2**: One-poll-cycle escalation delivery. Any `page-owner` decision recorded
   at poll N is delivered by the next `OwnerRelay.poll()`; no page survives
   two polls; working lanes produce no pages.
   → `test_escalation.py::test_one_poll_cycle_delivers_every_pending_page`,
   `::test_ruling_requests_and_hard_blocks_page_immediately`,
   `::test_working_lanes_escalate_nothing`.
- **AC-3**: Bounded self-heal. `blocked-recovery`/`no-artifact` self-heal exactly
   `max_self_heal_attempts` times, then page with rule
   `self-heal-budget-exhausted-pages-owner`; `needs-deep-review` never
   self-heals.
   → `test_escalation.py::test_blocked_recovery_self_heals_within_budget_then_pages`,
   `::test_no_artifact_cycles_share_the_self_heal_budget`,
   `::test_deep_review_never_self_heals_even_under_budget`.
- **AC-4**: Noise policy. 57 identical events collapse into one entry with
   `occurrences == 57`; caps bind per lane and overall with a visible
   suppressed count; window-expired repeats start fresh entries.
   → `test_attention.py::test_identical_repeats_collapse_into_one_entry`,
   `::test_events_over_cap_are_counted_never_stored`,
   `::test_total_cap_binds_even_across_lanes`,
   `::test_repeat_after_window_expires_starts_a_fresh_entry`.
- **AC-5**: Decision relay boundary. Each documented scope maps to the documented
   verdict; relaying an owner-must-post ruling raises `RelayProhibited`;
   executed relays carry full provenance; anonymous relays and unknown
   rulings are rejected; tampered re-recording is rejected.
   → `test_decision_relay.py::test_scope_decides_relayability`,
   `::test_relaying_an_owner_must_post_ruling_is_prohibited`,
   `::test_relay_carries_full_provenance`,
   `::test_anonymous_relay_is_rejected`,
   `::test_re_recording_a_ruling_with_different_text_is_a_protocol_error`.
- **AC-6**: Agent-to-agent needs no human relay. A declared dependency plus a
   producer's announcement make the work visible via `ready_for` with no
   other actor; one announcement unblocks all waiters; consumption is
   per-lane; cert evidence publishes and retrieves by work id.
   → `test_handoffs.py::test_dependency_announcement_unblocks_without_a_human`,
   `::test_two_waiters_are_unblocked_by_one_announcement`,
   `::test_consuming_removes_only_your_own_ready_announcement`,
   `::test_cert_evidence_publish_and_retrieval`.
- **AC-7**: Production entry point. The CLI applies a JSON command envelope
   covering every channel and prints the daily digest; malformed envelopes,
   unknown ops, unknown conditions, and prohibited relays exit 2 with an
   error on stderr.
   → `test_cli.py::test_envelope_end_to_end_renders_the_digest`,
   `::test_unknown_op_is_a_command_error`,
   `::test_main_rejects_invalid_json_with_exit_two`,
   `::test_relay_prohibition_surfaces_as_command_error`.
