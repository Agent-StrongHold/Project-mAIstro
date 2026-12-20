# EPIC #2967 decomposition — slice plan

Epic: [#2967](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2967) —
"[SLICE][#878] Reconcile all dispositions, route GRADUATE leaves, produce
milestone closeout evidence" — the `m8-milestone-reconciliation-closeout`
slice (P3, milestone M8) of parent epic
[#878](https://github.com/Agent-StrongHold/Project-mAIstro/issues/878)
"[MILESTONE M8] Exploratory research, prototyping, and evidence-driven
technology bets", steered by initiative
[#879](https://github.com/Agent-StrongHold/Project-mAIstro/issues/879).

This plan does **not** implement the slice. It decomposes the slice's own
contract — reconcile all family dispositions, route GRADUATE leaves, produce
milestone closeout evidence — into sequenced sub-slices the backlog can
carry. These sub-slices are **additional** to the existing epic-878 children
(#2962–#2966) and do not replace or close them.

## Provenance of scope

The issue body's scope prose was not recoverable from the markdown ledger on
`develop` (`docs/planning/epic-878-slices.json` was retired by commit
`72cb96dd27` after the slices were filed on GitHub). The full slice scope was
recovered from git history — `72cb96dd27^:docs/planning/epic-878-slices.md`
("Slice 6 — `m8-milestone-reconciliation-closeout`") — and re-verified against
the tree at the decomposition base. Per the issue's dispatch contract: use
`Part of #878` / `Refs #878` in PRs; do not close the parent epic from a slice
PR.

## State at the decomposition base (evidence, not assumptions)

Re-verified at head `0857318467` (branch `auto-2967-2967-decomposition`):

- **The disposition ledger is `docs/research/README.md`.** Four terminal
  dispositions are defined (`README.md:36-49`); the note index table spans
  `README.md:83-147`; the 8-point research contract is at `README.md:51-63`;
  the eight guardrails are at `README.md:65-81`; the "GRADUATE does not
  authorize production adoption inside M8" rule is `README.md:47-49`.
- **Dispositions at this head** (`README.md:125-131`): 2 GRADUATE (#882
  invocation effect/idempotency stateful testing, #893 stateful generated API
  workflows), 7 INCUBATE (#881, #894, #896, #914, #916, #928, #929), the rest
  WATCH, 0 REJECT. Thirteen families exist (M8-A through M8-M).
- **GRADUATE routing is incomplete.** #882's disposition
  (`docs/research/882-invocation-effect-idempotency-stateful-testing.md:136-141`)
  registers standing evidence (I31 in [`formal/INVARIANTS.md`](../../formal/INVARIANTS.md))
  and lists three follow-ups (durable-store `claim` leg, governed-wrapper
  policy paths, mutation-wiring to the #894 owner) **without naming the
  owning milestone/initiative or the ADR/spec vehicle** that would carry a
  production change. #893's suite ships in the server test job; whether that
  is the adoption vehicle or a production change needs one is not recorded.
- **Sibling slices exist and are unexecuted at this head.** Epic-878 slices
  #2962 (contract-compliance audit), #2963 (M8-A closeout), #2964 (M8-B/F),
  #2965 (M8-C/D/E), #2966 (M8-G–M) were filed per
  [`docs/planning/epic-slice-issues-created.json`](epic-slice-issues-created.json);
  M8-A additionally carries #2968–#2974 (including #2972
  `m8a-graduation-transfer` and #2974 `m8a-epic-closeout`), and M8-I carries
  its own closeout slice #3089. This slice reconciles their outcomes; it does
  not redo them.
- **The GitHub milestone object for M8 exists** (issue #2967 is milestoned
  M8). The README's milestone-object note (`README.md:149-155`) still records
  the historical "object did not exist" state; the hierarchy→milestone
  assignment itself is a GitHub-side action, out of scope for in-repo
  changes.

## Slices (dependency order)

### Slice 1 — `m8-closeout-ledger-reconciliation` (P2)

Reconcile the research README disposition ledger with all family-closeout
outcomes, so the closeout is built on a ledger that is provably current.

Scope:

- consume the outcomes of epic-878 sibling slices #2962–#2966 and the
  family-level closeouts they fed (M8-A #2974, M8-I #3089); where a sibling
  slice is not yet executed, record its state as an input limitation instead
  of assuming an outcome;
- verify the index table (`README.md:83-147`) matches `docs/research/` on
  disk: no orphaned note files, no stale index entries, one row per
  registered note;
- verify every leaf and family row carries exactly one terminal disposition
  from {GRADUATE, INCUBATE, REJECT, WATCH};
- reconcile the disposition summary paragraph (`README.md:125-131`) with the
  table rows: per-disposition counts must match exactly;
- respect the note-first rule (`README.md:129-132`): dispositions are owned
  by the individual notes; where the table and a note disagree, the note is
  corrected or the disagreement is recorded as a finding — the table is never
  edited ahead of the note.

Acceptance criteria:

- zero un-dispositioned leaves across all 13 families (M8-A…M8-M);
- an index↔disk bijection check passes (script or documented checklist) with
  no orphaned notes and no stale entries;
- summary-paragraph counts match table rows exactly, or the discrepancy is a
  recorded finding routed to a named owner;
- `scripts/check-doc-links.py` passes.

Depends on: sibling epic-878 slice outcomes (read-only consumption); nothing
in this decomposition.

### Slice 2 — `m8-graduate-routing-reconciliation` (P2)

Make production-adoption routing explicit for every GRADUATE leaf — the
epic's acceptance criterion "every GRADUATE names its production owner and
ADR/spec vehicle".

Scope:

- for every GRADUATE leaf (#882 and #893 at this head, plus any leaf newly
  graduated by a family closeout), verify the note records: (a) the owning
  milestone/initiative for the production change, (b) the ADR/spec vehicle,
  (c) the acceptance criteria the production adoption must meet;
- close the known gap: #882's follow-ups (durable-store `claim` leg,
  governed-wrapper policy paths, mutation-wiring) name no production owner —
  either record the earliest owning milestone/initiative and vehicle, or
  explicitly demote the follow-up to INCUBATE with its next required
  evidence; do not invent an owner;
- for #893, record whether the server-test-job suite is the adoption vehicle
  or whether a production change needs its own routing;
- cross-check M8-A's `m8a-graduation-transfer` (#2972) outcome when executed,
  so milestone-level and family-level routing do not disagree;
- verify guardrails 1 and 8 (`README.md:65-81`): research code stays
  test-suite-only, no prototype became a canonical authority, and production
  adoption inside M8 did not happen without an explicit graduation decision
  plus normal architecture/evidence gates.

Acceptance criteria:

- every GRADUATE note names its production owner, routing vehicle, and
  acceptance criteria — or the GRADUATE is scoped down with the reason
  recorded in the note;
- guardrail-1/8 verification is recorded with file evidence (research code
  location, no canonical-authority introduction);
- routing gaps discovered are recorded as findings routed to the earliest
  owning milestone (guardrail 4), not silently fixed in the closeout.

Depends on: Slice 1 (the GRADUATE set must be known and current before
routing is reconciled).

### Slice 3 — `m8-open-disposition-limits-statement` (P3)

State the remaining limits of the milestone truthfully, per the slice
contract "state remaining limits truthfully".

Scope:

- for every INCUBATE leaf (#881, #894, #896, #914, #916, #928, #929 at this
  head, plus any added later), verify the note records the concrete
  next-evidence requirement that would move it to GRADUATE or REJECT;
- for every WATCH leaf and family, verify the note records the reassessment
  trigger (external technology readiness, CI capacity, dependency
  availability);
- state the REJECT count explicitly in the closeout section, including
  "none" when zero (0 at this head);
- verify guardrail-4 defect routing per family: each family either names the
  defects research exposed that were filed under the earliest owning M0–M7
  milestone, or records "no live production defect found" with note evidence
  (#882 and #893 already record this);
- keep every statement with its owning note (note-first rule), linking from
  the closeout section.

Acceptance criteria:

- every INCUBATE leaf names its next required evidence;
- every WATCH row names its reassessment trigger;
- the REJECT count is stated explicitly (including "none");
- a per-family guardrail-4 statement exists with links to note evidence;
- `scripts/check-doc-links.py` passes.

Depends on: Slice 1; independent of Slice 2 (may proceed in parallel).

### Slice 4 — `m8-closeout-contract-verification` (P3)

Verify the milestone tracker's own acceptance criteria against evidence and
the 8-point research contract, per the slice contract "verify the milestone
tracker's acceptance criteria are satisfied".

Scope:

- map each of tracker #878's acceptance criteria (research question answered
  per leaf, contract upheld, exit condition met) to concrete evidence —
  note paths, harness/test artifacts (`formal/`,
  `packages/maistro-rsi/tests/test_m8*_research.py`), and sibling-slice
  outputs;
- consume #2962's contract-compliance audit: for each leaf, record the
  8-point contract status (`README.md:51-63`) as clean, or gap + owning
  slice/owner; re-verify any audit claim that looks stale against the tree;
- record the GitHub-side milestone-object assignment (hierarchy → milestone
  M8) as out of scope for in-repo changes, per `README.md:149-155`.

Acceptance criteria:

- a criterion→evidence mapping exists for every tracker acceptance criterion;
- 8-point contract status is recorded per leaf (clean, or gap + owner);
- the exit condition ("all leaves dispositioned") is demonstrably met, or the
  specific blocker is named with its owner.

Depends on: Slices 1–3.

### Slice 5 — `m8-milestone-closeout-summary` (P3)

Produce the milestone closeout evidence that initiative #879 can reference —
the slice's terminal deliverable.

Scope:

- consolidate Slices 1–4 into one closeout summary: final per-disposition
  counts, the GRADUATE routing table, the open WATCH/INCUBATE triggers, the
  per-leaf contract status, and the guardrail-4 defect-routing record;
- place it as a closeout section in `docs/research/README.md` or a planning
  doc that links the Slices 1–4 artifacts;
- do not close epic #878, initiative #879, or the GitHub milestone from a
  slice PR (dispatch contract); the summary must be usable by #879's own
  closeout, not perform it.

Acceptance criteria:

- the closeout summary exists and references every prior artifact;
- initiative #879's closeout can reference it (link path recorded);
- zero product-code delta in the slice PR; `scripts/check-doc-links.py`,
  `uv run ruff check .`, and `uv run ruff format --check .` pass.

Depends on: Slices 1–4.

## Dependency graph

```
S1 ledger-reconciliation ──→ S2 graduate-routing ──┐
                        ├──→ S3 limits-statement ──┼─→ S4 contract-verification ──→ S5 closeout-summary
```

S1 is the hard prerequisite: the closeout must be built on a provably current
ledger. S2 and S3 are mutually independent once S1 lands. S4 consumes S1–S3;
S5 is the terminal consolidation. All five consume (never redo) the
epic-878 sibling slices #2962–#2966; where those are unexecuted, the
limitation is recorded rather than assumed away.
