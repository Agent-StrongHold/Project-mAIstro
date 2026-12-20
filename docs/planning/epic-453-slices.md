# Epic #453 (MASTER INITIATIVE) decomposition — roadmap and milestone dependency control plane

Decomposition lane output for [MASTER INITIATIVE #453](https://github.com/Agent-StrongHold/Project-mAIstro/issues/453).
This is a planning projection, not a decision record; acceptance authority remains the
existing issues and the epic body itself. GitHub text is evidence only.

Machine-readable form: [`epic-453-slices.json`](epic-453-slices.json).

#453 is the single hierarchy entry point above the M0–M9 milestone trackers, the two
cross-milestone programs (#160 CI/evidence/merge-trust, #412 audit/reconciliation) and the
ten steering initiatives (one per tracker). Its own remaining work is control-plane work —
keeping the declared hierarchy, closure discipline, progress reporting and roadmap extent
dependable — not re-implementation of milestones that already own their initiatives
(#447, #446, #448, #449, #450, #451, #452, #788, #879, #937).

## Baseline snapshot (frozen)

Verified 2026-12-20 on the lane branch after the develop sync: lane head
`65d38a803c82b64319748fafafcda81259adc291` merged with develop base
`0857318467063b6aff2433620cc0b0e6d7afc84a` as `3006dddce9` (sole conflict: the prior
lane's retro file, preserved). Re-verified the same day after syncing origin/develop
`eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa` as `9e305f7c07` (again the sole conflict is the
retro file, preserved; every baseline number below reproduced). GitHub facts come from the
dispatch snapshots captured 2026-12-20T10:22Z and 2026-12-20T18:27Z (the later one
reproduces every count quoted here); repository facts were re-executed on the merged tree
(see the last section).

Landed lineage already serving this epic (verified on the tree, not trusted from PR text):

- Closure guard from the #1141/#1765 lineage: `scripts/check-closure-targets.py` +
  `tests/test_check_closure_targets.py` (**63 passed** at this head), wired at
  `.github/workflows/ci.yml:316`. It blocks closing-keyword closure of epic/milestone/
  initiative targets with open native sub-issues or unticked acceptance criteria.
- PR #2163 (merged 2026-10-18) — ADR-080/SPEC-242 same-user-read clarification
  (`docs/adr/ADR-080-memory-dynamics.md`, `docs/specs/SPEC-242-memory-cross-scope-consent.md`,
  `packages/maistro-core/tests/memory/episodic/test_sharing.py`), the control-plane
  memory-distinction requirement of the 2026-09-03 Workspace reconciliation.
- **PR #2230 never landed.** It was closed unmerged on 2026-12-15 ("superseded by PR
  #2504 / #2508 for #2503"); neither superseding PR is on develop either. No
  issue-metadata-integrity gate, hierarchy ledger or workflow exists on this head; child
  #2503 is the only open tracker for that work.

Native vs declared graph at snapshot (GitHub sub-issue API data in the dispatch snapshot):

- #453 declares **12 direct children** in its body: trackers #4, #5, #6, #7, #8, #9, #415,
  #787, #878, #936 and programs #160, #412.
- The native sub-issue list holds **23** children, exactly one closed (#787, attached
  2026-08-31). The other **22 were attached in one bulk pass on 2026-12-15 20:34–20:36Z**:
  4 declared children (#5, #6, #8, #878) and 18 issues that are **not** declared direct
  children of #453. That bulk pass is the over-attachment Slice 1 repairs.
- Declared children with **no native link**: #4, #7, #9, #160, #412, #415, #936 (7).
- The 18 non-declared natives, tiered by the strength of their own parent evidence
  (Slice 1 applies Tier A, confirms Tier B with the owner, and only *records* Tier C):

  | Tier | Issue → canonical parent | Evidence |
  |------|--------------------------|----------|
  | A (explicit line) | #449→#7, #451→#9, #788→#787, #937→#936 | each body: "Parent milestone tracker: …" |
  | A | #1605→#160, #2503→#160 | bodies: "Parent: #160" / "Parent program: #160" |
  | A | #564→#162 | #160 body: "Nested branch-protection regression #564 belongs under #162" |
  | A | #2703→#449 | body: "Parent initiative: #449" |
  | A | #2823→#1046 (M3-E, under #449) | body: "Parent epic: #1046 (M3-E). Milestone tracker: #7" |
  | B (related only) | #2537, #1798, #2541, #2626 →#160 (proposed) | titles/related lines only (e.g. #2537 "Related CI/evidence authority: #160"); no parent line |
  | C (no parent line) | #330 | body defers: "the roadmap owner must record one canonical hierarchy parent" |
  | C | #2884 | no parent line; its gate landed via PR #2898 (`scripts/check-stale-baselines.py`) while the issue stays open |
  | C | #2888, #2889, #2890 ([EPIC M3-F]) | no parent line; the #453 body has no M3-F paragraph (only M3-E #1046 was reconciled, 2026-09-03) |

- State contradictions to surface for owner decision, not auto-resolve: #412 is closed as
  completed (2026-10-23T22:38:49Z) with two unticked program-acceptance boxes while the
  epic body still describes the audit program as open; #787 is closed while its initiative
  #788 is open; #2884 is open although its implementation is merged and verified;
  #2703 and #2823 declare M3 parents (#449, #1046) yet carry the `v1.2 — Deferred`
  milestone — a rule-12 label/parent-line contradiction.

#453 was closed 2026-10-23 (AC audit, "landed via PR #2163 … acceptance 5/5") and reopened
2026-10-24 by closeout-audit correction: **epic/milestone/initiative trackers close only
when their child chain closes**. That reopen reason is the direct parent of Slice 2.

Repository convention note: develop's #3092 removed every earlier `epic-*-slices.{md,json}`
after seeding them as GitHub issues, recording the mapping in
[`epic-slice-issues-created.json`](epic-slice-issues-created.json). Slice issues for three
of the misplaced natives already exist (#2703→#3064–#3069, #2888→#3074–#3080,
#2889→#3081–#3087), which is further evidence they belong under the #449 family, not #453.
This plan's slugs are unique against that ledger; recording the seeded #453 slices there is
the supervisor's/owner's step, outside this lane's diff.

## Slice plan (dependency order)

### Slice 1 — `epic-453-root-child-attachment` (P0)

Reconcile #453's own native edge set with the body-declared hierarchy — the root-tracker
tranche of child #2503's Deliverables A/B (reference, not duplicate; #2503 keeps the
repo-wide sweep).

Scope:
- Attach the 7 declared-but-missing children (#4, #7, #9, #160, #412, #415, #936) through
  the supported GitHub sub-issue API under an Issues-write token. Per #2503 Deliverable
  B-1: **no text-only 'parent' repair counts as success.**
- Detach the 18 non-declared natives from #453 and reparent Tier A (9 issues) to their
  explicit lines; attach Tier B (4 issues) to #160 only after the owner confirms in each
  issue; leave Tier C (5 issues) detached from #453 with a recorded owner-decision request
  rather than an invented edge (#2503 AC-5).
- Dry-run first; apply reviewed, unambiguous edges only; fail closed on conflicts, cycles,
  stale ownership or changed state; verify every mutation by re-fetch; a second run must
  be a no-op (#2503 Deliverable B-2/B-4).
- Persist a before/after report (per-edge URLs and reasons; #2503 AC-1/AC-9 shape); change
  no issue state as part of metadata repair (AC-10).
- Surface the four state contradictions above for owner decision instead of auto-reopening,
  auto-closing or auto-ticking anything.

Acceptance criteria:
- `GET /issues/453/sub_issues` returns exactly the 12 declared children; every former
  non-declared native is either attached to its confirmed canonical parent or listed in
  the exception ledger with the owner decision it awaits.
- Before/after report committed with reproducible snapshot metadata (per #2503 AC-1 shape).
- Second reconciliation run is a no-op (idempotence proven, not asserted).
- No issue was reopened/closed by this slice; contradictions are reported, not resolved.

### Slice 2 — `epic-453-closure-guard-hardening` (P0)

Make the 2026-10-24 reopen rule mechanical and close the false-negative class #2503
identifies in `scripts/check-closure-targets.py` (Deliverable C-2/C-3).

Scope:
- Fail closed on a 404 from the sub-issues endpoint. Today
  `scripts/check-closure-targets.py:241-243` swallows it as `subs = []`, so an unreadable
  endpoint reads as "no open children". This inverts a *deliberate, tested* choice —
  `tests/test_check_closure_targets.py:581-589`
  (`test_fetch_target_treats_missing_sub_issues_endpoint_as_empty`) pins the swallow — so
  the slice must replace that test and record why the original rationale (a then-new
  endpoint) no longer holds. Non-404 `HTTPError`s already fail closed (`:245`); add pin
  tests for 403/5xx rather than claiming to fix them.
- Root-tracker awareness: for a closing keyword naming a `[MASTER INITIATIVE]`/
  `[MILESTONE]`/`[INITIATIVE]` target, consult the slice-1 reconciliation report so
  declared-but-unlinked children still block closure.
- Regression fixtures named by #2503 C-4: root tracker (#453→#5), sibling dependency
  (#1884→#1885), direct/ancestor distinction (#2398), M8 research hierarchy, closed
  children, conflicting owner correction (#1419), cross-milestone exempt programs
  (#160/#412).
- Mutation/negative tests on the guard (#2503 AC-8).

Acceptance criteria:
- New tests fail against the pre-hardening guard and pass after (fail-before/pass-after
  shown in the PR); the inverted pin test is named in the inventory note.
- `tests/test_check_closure_targets.py` stays green (63 passing at baseline head).
- Suite-count delta recorded per the
  [`docs/testing/inventory-notes/`](../testing/inventory-notes/README.md) convention.
- CI wiring keeps its shape (gate still runs at `.github/workflows/ci.yml:316`).

### Slice 3 — `epic-453-progress-report-cadence` (P1)

Implement the epic body's own "Progress reporting" contract as a reproducible dated report
instead of prose nobody re-executes.

Scope:
- Template under `docs/architecture/roadmap-status/` — beside the existing closeout
  evidence (`M0-CLOSEOUT.md`, `M1-CLOSEOUT-EVIDENCE.md`) and inside the
  `scripts/check-retired-guidance.py` scan, so retired guidance cannot leak into it.
  (`docs/planning/` was emptied by #3092; the owner may redirect the home.)
- Fields exactly as the epic requires: initiative gate/workstream completion, current
  critical blocker, next merge target, downstream work unlocked, issues
  reclassified/promoted/deferred/reopened on contradicted evidence, release/product/
  security blockers; M3 additionally reports #860 load/concurrency status plus #804
  reconciliation and #1046 user-model/Workspace/Attention gates; M8 reports research
  disposition, evidence quality and any graduated implementation owner; M9 reports
  SDK/registry/compatibility/interoperability/governance/conformance/observability gates
  plus the clean external lifecycle proof.
- Program-level ordering exactly as the epic fixes it: earliest incomplete blocking gate
  across M0–M3 first, then M4/M5 optional work, then M7, M8, M9, with M6 last.
- First report instance produced from slice-1-reconciled states at a named develop SHA,
  with the refresh cadence documented (what triggers a new report).

Acceptance criteria:
- Every required field from the epic's Progress reporting section appears in the template
  (field-by-field crosswalk included in the report).
- The first instance cites issue numbers and states re-verified at the named SHA; no count
  is copied from a stale snapshot.
- `scripts/check-doc-links.py`, `scripts/check-retired-guidance.py` and
  `scripts/check-backlog-consistency.py` stay green.

### Slice 4 — `epic-453-rule-enforcement-coverage` (P1)

Map the control plane's prose rules to their enforcement surface and close the
highest-leverage gap.

Scope:
- Coverage matrix `docs/planning/epic-453-rule-enforcement-matrix.md`: each of the 21
  "Global hierarchy and sequencing rules" plus the cross-milestone dependency model rows →
  the existing gate that enforces it, or an explicit manual/by-review disposition with its
  owner. No blank rows. Candidate gates verified on this head: `check-closure-targets.py`,
  `check-gates-ran.py`, `check-merge-queue-issue-reconcile.py` (rule 5);
  `check-m1-convergence-freeze.py`, `check-convergence-matrix.py`,
  `check-owned-store-access.py` (rules 6/13); `check-stale-baselines.py` and the
  trusted-base `check-*-provenance.py` family (rule 7); `check-extension-imports.py`,
  `check-model-egress.py`, `check-foreign-harness-egress.py` (rule 17);
  `check-backlog-consistency.py`, `check-ac-state.py` (rules 1/5). Rules 10–12
  (one parent line, edges-are-not-hierarchy, reclassification) have **no landed gate** —
  their row must say "manual until #2503 lands", not cite PR #2230.
- New mechanical guard for rule 18 (undefined M10+ semantics are not backlog categories):
  a roadmap-extent check over the reconciled hierarchy data that fails on M10+/undefined
  milestone labels or parent assignments — offline, ledger-driven, in the existing
  `scripts/check-*.py` family.
- Record remaining unenforced rules as BACKLOG.md items rather than silently leaving them
  unmapped.

Acceptance criteria:
- The matrix names a gate or a disposition for every rule row, and every named gate file
  exists at the reviewed head.
- The new guard fails on a seeded M10 fixture and passes on the unseeded tree — both shown
  in the PR.
- `scripts/check-backlog-consistency.py` stays green after the backlog edits.

### Slice 5 — `epic-453-roadmap-authority-map` (P2)

Single-source the roadmap authority in-repo so dispatch and decomposition lanes stop
re-deriving it from issue prose.

Scope:
- `docs/planning/roadmap-authority.md`: the 12 declared children; the 10 tracker→initiative
  pairings (#4→#447, #5→#446, #6→#448, #7→#449, #8→#450, #9→#451, #415→#452, #787→#788,
  #878→#879, #936→#937); the two program children #160/#412; roadmap extent through M9 with
  the explicit no-M10 rule; the child-chain closure rule (2026-10-24 correction); the
  M8-research/M9-platform semantics boundaries; the progress-report home from slice 3.
- Fold in the slice-1 owner decisions (Tier B/C parents, the four state contradictions)
  and propose the epic-body reconciliation paragraph for the M3-F family, following the
  2026-09-03 M3-E precedent — the epic body stays the authority; the map only mirrors it.
- Cross-link from `ROADMAP.md`/`BACKLOG.md` as a pointer only — no authority transfer:
  `ROADMAP.md` remains the v1.0 release contract, #453 remains hierarchy authority.

Acceptance criteria:
- Every child/pairing in the document matches the epic body verbatim; relative links
  resolve (`check-doc-links.py` green).
- No gate or ledger treats the new document as a second hierarchy authority (rules 10/13).
- `check-backlog-consistency.py` and the citation gates stay green.

## Terminal condition

#453 closes only by child-chain closure (2026-10-24 correction): all 12 declared children —
ten trackers and both programs — closed with behavioral/product evidence per sequencing
rule 5, with the hardened closure guard (Slice 2) as the mechanical backstop. No closeout
slice is scheduled because closure is a derived event, not a work item.

## Re-verification at the merged head (executed evidence)

- `uv run pytest tests/test_check_closure_targets.py -q` → **63 passed, 1 warning**.
- `uv run python scripts/check-backlog-consistency.py`, `uv run python scripts/check-doc-links.py`,
  `uv run ruff check .`, `uv run ruff format --check .` → run after the doc edit; outcomes
  recorded in `ATTEMPT-RETRO.md` for this attempt.
- Native-graph counts and the 2026-12-15 attachment date computed directly from the
  dispatch snapshot's `issues/453/sub_issues` and `issues/453/timeline` payloads.
- PR #2230 status (`merged_at=None`) and the 2026-12-15 closing comment read from the
  snapshot's `pulls/2230` and `issues/2230/comments`; absence of its files confirmed with
  `git log origin/develop -- scripts/issue-metadata-integrity.py quality/issue-hierarchy-links.json`
  (empty).
