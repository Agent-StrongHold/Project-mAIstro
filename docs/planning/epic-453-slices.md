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

Verified 2026-12-20 at lane head `83b9d032a8228845e2800e8414af2cee9148eebc`
(develop base named by the lane: `0857318467063b6aff2433620cc0b0e6d7afc84a`), against the
dispatch snapshot captured 2026-12-20T09:18Z plus read-only checks on this tree.

Landed lineage already serving this epic (verified on this tree, not trusted from PR text):

- Closure guard from the #1141/#1765 lineage: `scripts/check-closure-targets.py` +
  `tests/test_check_closure_targets.py` (**63 passed** at this head), wired at
  `.github/workflows/ci.yml:316`. It blocks closing-keyword closure of epic/milestone/
  initiative targets with open native sub-issues or unticked acceptance criteria.
- PR #2163's ADR-080/SPEC-242 same-user-read clarification
  (`docs/adr/ADR-080-memory-dynamics.md`, `docs/specs/SPEC-242-memory-cross-scope-consent.md`,
  `packages/maistro-core/tests/memory/episodic/test_sharing.py`) — the control-plane
  memory-distinction requirement of the 2026-09-03 Workspace reconciliation.
- PR #2230's issue-metadata-integrity gate/ledger is **not** on this head (it landed on
  newer develop); child #2503 tracks the remaining hierarchy enforcement.

Native vs declared graph at snapshot (GitHub sub-issue API data in the dispatch snapshot):

- #453 declares **12 direct children** in its body: trackers #4, #5, #6, #7, #8, #9, #415,
  #787, #878, #936 and programs #160, #412.
- Native sub-issue list holds **23** children, exactly one closed (#787).
- Declared children natively attached: #5, #6, #8, #787, #878 (5 of 12 — partial repair
  since #2503's 2026-11-22 audit, which found only #787 attached).
- Declared children with **no native link**: #4, #7, #9, #160, #412, #415, #936 (7).
- Non-declared natives, by their canonical parent line per the epic body and program
  bodies: tracker→initiative grandchildren #449→#7, #451→#9, #788→#787, #937→#936;
  #160-program children #330, #1605, #1798, #2503, #2537, #2541, #2626 (→#160) and
  #564→#162 (per #160's nesting note); M3 epics #2703, #2823, #2888, #2889, #2890 (→#449
  family); #2884 whose declared parent is not resolvable from this snapshot (verify, do
  not guess).
- State contradictions to surface for owner decision, not auto-resolve: #412 is closed as
  completed (2026-10-23T22:38:49Z) with two unticked program-acceptance boxes while the
  epic body still describes the audit program as open; #787 is closed while its initiative
  #788 is open.

#453 was closed 2026-10-23 (AC audit, "landed via PR #2163 … acceptance 5/5") and reopened
2026-10-24 by closeout-audit correction: **epic/milestone/initiative trackers close only
when their child chain closes**. That reopen reason is the direct parent of Slice 2.

## Slice plan (dependency order)

### Slice 1 — `epic-453-root-child-attachment` (P0)

Reconcile #453's own native edge set with the body-declared hierarchy — the root-tracker
tranche of child #2503's Deliverables A/B (reference, not duplicate; #2503 keeps the
repo-wide sweep).

Scope:
- Attach the 7 declared-but-missing children (#4, #7, #9, #160, #412, #415, #936) through
  the supported GitHub sub-issue API under an Issues-write token. Per #2503 Deliverable
  B-1: **no text-only 'parent' repair counts as success.**
- Reparent the non-declared natives to their canonical lines: #449→#7, #451→#9, #788→#787,
  #937→#936; #330, #1605, #1798, #2503, #2537, #2541, #2626→#160; #564→#162;
  #2703/#2823/#2888/#2889/#2890→#449 family; resolve #2884's declared parent from its body
  first, then attach.
- Dry-run first; apply reviewed, unambiguous edges only; fail closed on conflicts/cycles;
  verify every mutation by re-fetch; a second run must be a no-op.
- Persist a before/after report (per-edge URLs and reasons); change no issue state as part
  of metadata repair.
- Surface the two state contradictions above for owner decision instead of auto-reopening
  or auto-ticking anything.

Acceptance criteria:
- `GET /issues/453/sub_issues` returns all 12 declared children; no native child whose
  canonical parent line names a different parent remains attached to #453 without a
  documented cross-milestone exception.
- Before/after report committed with reproducible snapshot metadata (per #2503 AC-1 shape).
- Second reconciliation run is a no-op (idempotence proven, not asserted).
- No issue was reopened/closed by this slice; contradictions are reported, not resolved.

### Slice 2 — `epic-453-closure-guard-hardening` (P0)

Make the 2026-10-24 reopen rule mechanical and close the false-negative class #2503
identifies in `scripts/check-closure-targets.py` (Deliverable C-2/C-3).

Scope:
- Fail closed when the native sub-issues endpoint returns 404, rate-limits, or a partial
  response — today a missing endpoint reads as "no children" (#2503's verified audit
  finding), which lets an ordinary parent with declared unresolved children pass.
- Root-tracker awareness: for a closing keyword naming a `[MASTER INITIATIVE]`/
  `[MILESTONE]`/`[INITIATIVE]` target, consult the slice-1 reconciliation report so
  declared-but-unlinked children still block closure.
- Regression fixtures named by #2503 C-4: root tracker (#453→#5), sibling dependency
  (#1884→#1885), direct/ancestor distinction (#2398), closed children, conflicting owner
  correction (#1419), cross-milestone exempt programs (#160/#412).

Acceptance criteria:
- New tests fail against the pre-hardening guard (fail-before/pass-after shown in the PR).
- `tests/test_check_closure_targets.py` stays green (63 passing at baseline head).
- Suite-count delta recorded per the `docs/testing/inventory-notes/` convention.
- CI wiring keeps its shape (gate still runs at `.github/workflows/ci.yml:316`).

### Slice 3 — `epic-453-progress-report-cadence` (P1)

Implement the epic body's own "Progress reporting" contract as a reproducible dated report
instead of prose nobody re-executes.

Scope:
- Template under `docs/planning/roadmap-status/` enumerating exactly the epic's required
  per-milestone fields: initiative gate/workstream completion, current critical blocker,
  next merge target, downstream work unlocked, issues reclassified/promoted/deferred/
  reopened on contradicted evidence, release/product/security blockers; M3 additionally
  reports #860 load/concurrency status plus #804 reconciliation and #1046 user-model/
  Workspace/Attention gates; M8 reports research disposition, evidence quality and any
  graduated implementation owner; M9 reports SDK/registry/compatibility/interoperability/
  governance/conformance/observability gates plus the clean external lifecycle proof.
- Program-level ordering exactly as the epic fixes it: earliest incomplete blocking gate
  across M0–M3 first, then M4/M5 optional work, then M7, M8, M9, with M6 last.
- First report instance produced from slice-1-reconciled states at a named develop SHA,
  with the refresh cadence documented (what triggers a new report).

Acceptance criteria:
- Every required field from the epic's Progress reporting section appears in the template
  (field-by-field crosswalk included in the report).
- The first instance cites issue numbers and states re-verified at the named SHA; no count
  is copied from a stale snapshot.
- `scripts/check-doc-links.py` and `scripts/check-backlog-consistency.py` stay green.

### Slice 4 — `epic-453-rule-enforcement-coverage` (P1)

Map the control plane's prose rules to their enforcement surface and close the
highest-leverage gap.

Scope:
- Coverage matrix `docs/planning/epic-453-rule-enforcement-matrix.md`: each of the 21
  "Global hierarchy and sequencing rules" plus the cross-milestone dependency model rows →
  the existing gate that enforces it (`check-closure-targets.py`, `check-ac-state.py`,
  `check-backlog-consistency.py`, registry gates, the PR #2230 metadata-integrity lineage)
  or an explicit manual/by-review disposition with its owner. No blank rows.
- New mechanical guard for rule 18 (undefined M10+ semantics are not backlog categories):
  a roadmap-extent check over the reconciled hierarchy data that fails on M10+/undefined
  milestone labels or parent assignments — offline, ledger-driven, in the existing
  `scripts/check-*.py` family.
- Record remaining unenforced rules as BACKLOG.md items rather than silently leaving them
  unmapped.

Acceptance criteria:
- The matrix names a gate or a disposition for every rule row.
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

## Re-verification at 83b9d032 (executed evidence)

- `uv run pytest tests/test_check_closure_targets.py -q` → **63 passed, 1 warning**.
- `uv run python scripts/check-backlog-consistency.py` → OK, 167 items, all citations resolve.
- `uv run ruff check .` → All checks passed (one pre-existing `# noqa` warning in
  `packages/maistro-core/src/maistro/graph/nodes/discovery_source_fetch.py:67`, untouched).
- `uv run ruff format --check .` → 8058 files already formatted.
- `uv run python scripts/check-doc-links.py` → 4037 markdown files scanned, 0 broken links.
- Native-graph counts in the baseline section computed directly from the dispatch
  snapshot's `issues/453/sub_issues` payload (23 items, set-differenced against the 12
  body-declared children).
