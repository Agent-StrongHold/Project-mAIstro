# M8-A next-evidence queue — the INCUBATE/WATCH leaves, ranked and deduplicated

Epic: #880. Slice: `m8a-next-evidence-queue` (issue #2973, slice 6 of the
[decomposition plan](#provenance)). Initiative: #879. Milestone tracker: #878.
Extracted at head `a2d6ae9cb11ac42732b809d9faa7c58a61f70ec9` on 2026-12-21.

This is the epic's exit queue. Every M8-A record now carries exactly one
#878 disposition — two GRADUATE (#882, #893), eleven INCUBATE, three WATCH,
plus the WATCH follow-up leaf #918 — but the non-graduated records state their
"next required evidence" as prose in fifteen different places, which is how
incubation becomes indefinite. This document turns that prose into one ranked,
deduplicated list: what would move each leaf off the fence, what it would cost,
whether it is M8's work or an owner's, and which leaves should simply close.

It is **advisory evidence**, like everything else under M8-A: it schedules no
gate, no CI job, no promotion and no production adoption, and it touches no
Goal, Run, NodeRun, Attempt or quality ledger. Nothing here closes an issue.

## Provenance

- Issue: [#2973](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2973),
  `m8a-next-evidence-queue`, P2, milestone M8, epic #880.
- Scope: slice 6 of the epic #880 decomposition. The issue body points at
  `docs/planning/epic-880-slices.json` on `origin/develop`, which was retired
  in `72cb96dd27` (doc/repo cleanup, #3092) together with its markdown plan;
  the slice's scope and acceptance were recovered from
  `git show 72cb96dd27^:docs/planning/epic-880-slices.md` §6. The JSON ledger
  never carried prose — only `slug`, `title` and `p`.
- Sources: the fifteen non-GRADUATE records under `docs/research/` (plus
  `docs/testing/failpoint-matrix-evidence.md` for #883 and
  `docs/testing/conformance-suite-evidence.md` for #892), each cited per entry.
- Machine-readable form: `packages/maistro-rsi/tests/test_m8a_next_evidence_queue.py`
  (a research harness, not product code). The section fenced by the
  `next-evidence-queue:begin` / `next-evidence-queue:end` HTML comment markers
  below is that module's `render_queue` output and is pinned to it by test;
  regenerate rather than hand-edit.

## Method

**Population.** The 15 non-GRADUATE records: #881, #883, #884, #885, #886,
#887, #888, #889, #890, #891, #892, #894, #896, #897 and the follow-up #918.
#882 and #893 are GRADUATE and have nothing to queue; their transfer is the
graduation-transfer slice's concern. Each record's disposition was read from
its own `## Disposition` section (the first #878 word there is the verdict),
not from the epic note's older summary.

**Triggers.** Each entry's trigger is the record's own "next required
evidence" / promotion / reassessment prose, restated with its `Graduate if` /
`Reject if` conditions. Where a record states no REJECT condition the entry
says so rather than inventing one.

**Deduplication.** Two leaves asking the same question share one entry, and
the merge is written down (see *Merges* in the generated section). Two merges
were found: the planned #884/#918 merge (the same model-checking question —
#918's INCUBATE trigger is already what #884's explicit-state checker
produced) and #883/#888, which both name the same `tasks/checkpoint.py`
failpoint/crash-injection seam. The harness rejects any leaf queued twice.

**Cost.** `Cost band` is a three-level ordinal for the *next* evidence, with
the record's measured number quoted beside it: `low` = seconds of CI or less
than a minute, no new service; `medium` = one to ten minutes, or an existing
service leg (the migrated PostgreSQL); `high` = more than ten minutes, a
runner/service not yet committed, or a standing human triage cost. Where the
record measured only the prototype, the band for the next evidence is marked
as an estimate.

**Proposals.** Every queued leaf is proposed for exactly one exit:

- `close` — no further M8 work. `watch-by-default`: the next evidence is
  passive (accrues while the existing harness keeps running) or waits on
  tooling/targets outside M8; the reassessment trigger re-opens it.
  `owner-handoff-complete`: the experiment is done and the remaining GRADUATE
  conditions are implementation/testing-owner actions the epic contract
  already routes (item 7).
- `follow-up-leaf` — a bounded experiment a future research epic should carry
  as a new leaf; the entry is that leaf's charter (seam, trigger, graduate /
  reject conditions, cost).

**Ranking.** Resolution order, lowest first: `proposal` (closures are
decisions the epic can take now, at zero cost), then `readiness` of the next
evidence (`runnable` < `blocked-owner` < `blocked-tooling`), then `cost band`
(`low` < `medium` < `high`), then `entry id` so the order is deterministic.
Every closure therefore precedes every follow-up, and the runnable, cheap
follow-ups lead the work list.

## Dependency reconciliation (slice 3)

The decomposition plan says slice 3 (the all-leaf ranked assurance matrix)
"drives the queue order". At this head that matrix has six baseline rows and
one technique row (the #881 linear precursor), so a net-score ordering would
rank one leaf and leave fourteen in an arbitrary tie. The resolution key above
is used instead, and it is stated so a reader can reproduce it. When slice 3
lands an all-leaf population, `rank_queue`'s key can be swapped for the
matrix's net score and this document regenerated; nothing else in the queue
depends on the order.

Slice 1 (the leaf evidence ledger) is also not landed at this head. The queue
takes from each record exactly what the ledger would carry — its terminal
disposition, its artifacts and its stated next evidence — by reading the
records directly, and the harness cross-checks all 17 dispositions against
the records' own `## Disposition` sections so the ledger cannot later
contradict the queue without a test failing. Merging this queue with the
ledger when it lands is a join on leaf number.

## The queue

<!-- next-evidence-queue:begin -->

### Ranked queue

| Rank | Entry | Leaves (disposition) | Proposal | Readiness | Cost band | Next evidence (trigger) |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `differential-reference-model-close` | #885 (INCUBATE) | close (watch-by-default) | runnable | low | Nothing a bounded experiment can produce: the record's two promotion paths are (a) the harness catching a real, non-injected implementation drift on a production seam, or (b) the runs owners adopting the differential property as a standing gate with an explicit maintenance grant for the oracle. Both accrue only while the harness keeps running; the 4-mutant detection advantage over the ordinary-assertion control group is already demonstrated. |
| 2 | `metamorphic-relations-close` | #889 (INCUBATE) | close (watch-by-default) | runnable | low | Both promotion criteria are passive: (a) a live defect caught by a metamorphic relation on current code, or (b) an owner adopting the pattern for one seam family with the production-path mutants kept as regression probes. Zero live defects at this head; the relations cost ~nothing and caught 9/9 seeded regressions. |
| 3 | `conformance-suites-close` | #892 (INCUBATE) | close (owner-handoff-complete) | blocked-owner | low | The record's four GRADUATE conditions are implementation/testing-owner actions, not experiments: route F3/F6 to the capability/invocation owner and F2/F5 to the durable-approval owner and retire the strict xfails as repairs land (F1/F4 already retired); fold ~30 near-duplicate per-implementation bodies into the shared matrix; add a real-backend CI leg (`MAISTRO_REQUIRE_PG_LEGS` + service container); extend the split to the next protocol. The Workshop composition stack (#2861) already adopted the shape. |
| 4 | `z3-smt-close` | #891 (WATCH) | close (watch-by-default) | blocked-owner | low | Re-engage only when a constraint-heavy decision surface appears whose valid-answer space is not a single point — the record's unclaimed examples: agent/capability assignment under eligibility and policy combinations, ownership exclusivity, or graph/delegation legality. Then re-run the measurement table on that target before deciding. |
| 5 | `lean-kernel-close` | #897 (WATCH) | close (watch-by-default) | blocked-tooling | low | All three reassessment triggers wait on tooling this repository's deterministic evidence path does not have: `elan` (Lean 4) in CI to check the five theorems and repair the sketches (under a day; a clean check is INCUBATE), then one evolution window with a checked kernel (GRADUATE only on measured yield), or REJECT if still no yield after it. |
| 6 | `model-checking-store-conformance` | #884 (INCUBATE), #918 (WATCH) | follow-up-leaf | runnable | low | A store-level state machine over the same bounded action vocabulary as `scripts/model_check_consumer_claim.py`, replaying the checker's traces as store command sequences and comparing outcomes — differential conformance at trace granularity, the graduation gate #884 names. #918's own INCUBATE trigger (a real-subsystem abstraction with non-spurious counterexamples) is already met by #884's artifact. |
| 7 | `parser-fuzz-second-boundary` | #896 (INCUBATE) | follow-up-leaf | runnable | low | (1) a campaign against one additional boundary — warden external-content parsing — to show escapes unit tests do not: breadth beyond one boundary is what would justify shared infrastructure; (2) re-run the same campaigns against the fixed boundaries — a clean campaign becomes the periodic harness, fixes that collapse into ordinary unit cases shrink the residual value toward REJECT. Leg (2) waits on the owners; leg (1) is runnable now. |
| 8 | `workspace-noninterference-vocabulary` | #886 (WATCH) | follow-up-leaf | runnable | low | Extend the harness vocabulary to one engine-backed leg (DAG-run execution first) and re-run the cross-workspace noninterference property: these are the surfaces where a breach would be most damaging and scattered assertions weakest. |
| 9 | `checkpoint-store-failpoint-replay` | #883 (INCUBATE), #888 (INCUBATE) | follow-up-leaf | runnable | medium | (1) extend the #883 failpoint lab to `tasks/checkpoint.py` and shutdown settlement; (2) #888 procedure steps 1-4: record representative live histories, replay each to canonical final state through the production seam and compare with the store's rows, inject crash windows at every durable-write boundary and replay from surviving state against the no-crash baseline, sweep checkpoint-at-every-prefix and the duplicate-delivery matrix with real leases; report holds/fails, defect counts, runtime at production sizes. |
| 10 | `crosshair-replay-triage-canary` | #890 (INCUBATE) | follow-up-leaf | runnable | medium | (1) a replay-triage wrapper and a bounded contract set for one real seam, run in CI for one release cycle with the false-positive rate measured on real PRs; (2) a reachability canary convention (a demonstrated `post: False`-style probe per contract) so vacuous greens are structurally impossible. |
| 11 | `execution-lifecycle-noderun-attempt-clock` | #881 (INCUBATE) | follow-up-leaf | runnable | medium | Extend the PgRunStore lifecycle state machine with a clock-controlling rule set (lease TTLs, reclaim sweep, renewal, parking — the record's 'most plausible' home of a real sequencing defect) and model NodeRun/Attempt; run the same model against the SQLite backend as the spine conformance suite parametrizes; survive one nightly soak at `MAISTRO_FORMAL_PG_EXAMPLES` in the low hundreds (the nightly is wired at this head). |
| 12 | `pg-race-harness-multiprocess-leg` | #887 (INCUBATE) | follow-up-leaf | runnable | medium | A true multi-process leg (subprocess actors) closing the 'process-like' gap for the read-none window witness, plus a PG 14/16 matrix leg for version sensitivity; fold the witness helpers into the shared test spine only if a third suite needs them. |
| 13 | `critical-zone-mutation-second-zone` | #894 (INCUBATE) | follow-up-leaf | runnable | high | The record's five-step procedure: select the next zone with `classify_zone`; exclude annotation/identity equivalents at generation time so triage sees only meaningful mutants; run the same cosmic-ray procedure and classify survivors with the taxonomy; move actionable survivors to zero with zone-owner issues and hold the zone at zero for one milestone. |

### Entries

#### `differential-reference-model-close` — Differential reference-model testing (linear Run lifecycle)

- **Leaves:** #885 (INCUBATE)
- **Target seam:** `maistro.runs.lifecycle.transition_run` against the independent reference model in `packages/maistro-core/tests/runs/test_m8a5_differential_reference_model_research.py`
- **Next evidence (trigger):** Nothing a bounded experiment can produce: the record's two promotion paths are (a) the harness catching a real, non-injected implementation drift on a production seam, or (b) the runs owners adopting the differential property as a standing gate with an explicit maintenance grant for the oracle. Both accrue only while the harness keeps running; the 4-mutant detection advantage over the ordinary-assertion control group is already demonstrated.
- **Graduate if:** a real (non-injected) drift is caught on a production seam; (b) is an owner decision
- **Reject if:** over a real evolution window, oracle transcription breaks on contract changes the ordinary suite plus mutation testing already catch while real finds stay at zero
- **Reassess on:** the first real find or the first oracle-transcription breakage recorded against the harness; otherwise the M8 exit review
- **Cost:** low — measured ~2 s per CI run; no further M8 compute — the next evidence is the harness's own running record over time
- **Readiness:** runnable
- **Proposal:** **close (watch-by-default)** — no further M8 work; the reassessment trigger below re-opens it.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** adoption as a standing gate is the Run/NodeRun/Attempt owners' decision (the record says so explicitly) and belongs to the graduation-transfer slice, not to this queue
- **Artifacts:** `packages/maistro-core/tests/runs/test_m8a5_differential_reference_model_research.py`
- **Sources:** `docs/research/885-differential-reference-model-testing.md`

#### `metamorphic-relations-close` — Metamorphic testing (transformation invariance over unknown-oracle outputs)

- **Leaves:** #889 (INCUBATE)
- **Target seam:** working-memory recall/projection, router filter/scorer, DAG validator — the relations in `packages/maistro-core/tests/research/test_m8a9_metamorphic_research.py`
- **Next evidence (trigger):** Both promotion criteria are passive: (a) a live defect caught by a metamorphic relation on current code, or (b) an owner adopting the pattern for one seam family with the production-path mutants kept as regression probes. Zero live defects at this head; the relations cost ~nothing and caught 9/9 seeded regressions.
- **Graduate if:** a live defect is caught by a relation on current code, or (b) an owner adoption
- **Reject if:** the record states no REJECT condition; one would need relations that add no detection beyond existing gates at material maintenance cost (none measured)
- **Reassess on:** the first live find attributed to a metamorphic relation; otherwise the M8 exit review
- **Cost:** low — measured ~nothing per run (relations are pure checks); no further M8 compute
- **Readiness:** runnable
- **Proposal:** **close (watch-by-default)** — no further M8 work; the reassessment trigger below re-opens it.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Artifacts:** `packages/maistro-core/tests/research/test_m8a9_metamorphic_research.py`
- **Sources:** `docs/research/889-metamorphic-testing.md`

#### `conformance-suites-close` — Adapter/store/provider conformance suites (contract/leg split)

- **Leaves:** #892 (INCUBATE)
- **Target seam:** `packages/maistro-core/tests/conformance/test_invocation_store_conformance.py` and the next protocol with 2+ implementations (events-subsystem `InvocationStore`)
- **Next evidence (trigger):** The record's four GRADUATE conditions are implementation/testing-owner actions, not experiments: route F3/F6 to the capability/invocation owner and F2/F5 to the durable-approval owner and retire the strict xfails as repairs land (F1/F4 already retired); fold ~30 near-duplicate per-implementation bodies into the shared matrix; add a real-backend CI leg (`MAISTRO_REQUIRE_PG_LEGS` + service container); extend the split to the next protocol. The Workshop composition stack (#2861) already adopted the shape.
- **Graduate if:** the strict xfails retire as repairs land and the PostgreSQL column stops skipping on PRs
- **Reject if:** would have required the suite to find only artifacts of its own harness — contradicted by F1/F4, ledger-level guarantee gaps every durable-store caller inherits
- **Reassess on:** the KNOWN_DIVERGENCES markers F2/F3/F5/F6 in the conformance suite change state
- **Cost:** low — measured ~2.4 s wall, +72 nodes on an existing suite; remaining conditions are owner work
- **Readiness:** blocked-owner
- **Proposal:** **close (owner-handoff-complete)** — no further M8 work; the reassessment trigger below re-opens it.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** F3/F6 -> capability/invocation owner; F2/F5 -> durable-approval owner (findings-to-owner ledger in the finding-owner-routing slice); fold/CI-leg/next-protocol -> testing owners
- **Artifacts:** `packages/maistro-core/tests/conformance/test_invocation_store_conformance.py`
- **Sources:** `docs/testing/conformance-suite-evidence.md`

#### `z3-smt-close` — Direct Z3/SMT modeling of a constraint-heavy decision

- **Leaves:** #891 (WATCH)
- **Target seam:** the schedule fire decision (`packages/maistro-core/tests/scheduling/_z3_fire_contract.py`, `test_engine_z3_conformance.py`); a future target whose valid-answer space is not a point
- **Next evidence (trigger):** Re-engage only when a constraint-heavy decision surface appears whose valid-answer space is not a single point — the record's unclaimed examples: agent/capability assignment under eligibility and policy combinations, ownership exclusivity, or graph/delegation legality. Then re-run the measurement table on that target before deciding.
- **Graduate if:** INCUBATE becomes live on such a target; GRADUATE would need a whole-space certificate on a target the functional tests do not already nearly duplicate
- **Reject if:** the record states none for the current target ('duplication is nearly total' is why it is WATCH)
- **Reassess on:** a constraint-interaction defect surfacing in assignment, ownership or graph-legality decisions
- **Cost:** low — measured millisecond queries once encoded; encoding effort and a dev-only solver dependency are permanent costs — none spent until a target appears
- **Readiness:** blocked-owner
- **Proposal:** **close (watch-by-default)** — no further M8 work; the reassessment trigger below re-opens it.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Artifacts:** `packages/maistro-core/tests/scheduling/_z3_fire_contract.py`, `packages/maistro-core/tests/scheduling/test_engine_z3_conformance.py`
- **Sources:** `docs/research/891-z3-smt-fire-decision.md`

#### `lean-kernel-close` — Lean/Leanstral + Rust/Aeneas correctness kernel

- **Leaves:** #897 (WATCH)
- **Target seam:** `LEAN_KERNEL`'s five theorems over the extracted lifecycle kernel
- **Next evidence (trigger):** All three reassessment triggers wait on tooling this repository's deterministic evidence path does not have: `elan` (Lean 4) in CI to check the five theorems and repair the sketches (under a day; a clean check is INCUBATE), then one evolution window with a checked kernel (GRADUATE only on measured yield), or REJECT if still no yield after it.
- **Graduate if:** a checked kernel finds or prevents a defect class the property/model suites do not
- **Reject if:** a checked kernel still shows no yield after one real evolution window at acceptable maintenance cost
- **Reassess on:** elan available in the CI image, or Charon/Aeneas able to translate the extracted kernel mechanically
- **Cost:** low — measured ~0.4 s CI for the equivalence machinery; < 1 day to repair sketches once elan exists; adding a Lean toolchain to CI is a CI-capacity decision outside M8
- **Readiness:** blocked-tooling
- **Proposal:** **close (watch-by-default)** — no further M8 work; the reassessment trigger below re-opens it.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Artifacts:** `packages/maistro-rsi/tests/test_m8a16_lean_rust_kernel_research.py`
- **Sources:** `docs/research/897-lean-leanstral-rust-aeneas-correctness-kernel.md`

#### `model-checking-store-conformance` — Concurrency model checking (explicit-state / TLA+-style) — store-level conformance

- **Leaves:** #884 (INCUBATE), #918 (WATCH)
- **Target seam:** execution-concurrency protocol guards vs. store transactions: `InMemoryRunStore` / `SqliteRunStore` driven over the checker's bounded action vocabulary (`formal/models/test_run_lease_fence.py` pattern)
- **Next evidence (trigger):** A store-level state machine over the same bounded action vocabulary as `scripts/model_check_consumer_claim.py`, replaying the checker's traces as store command sequences and comparing outcomes — differential conformance at trace granularity, the graduation gate #884 names. #918's own INCUBATE trigger (a real-subsystem abstraction with non-spurious counterexamples) is already met by #884's artifact.
- **Graduate if:** store transactions implement the atomicity the model assumes (traces agree), or a trace disagreement exposes a real defect routed to the execution-spine owner
- **Reject if:** guard restatement drift makes the model unmaintainable, or trace replay finds only harness artifacts
- **Reassess on:** any lease-semantics, recovery-cadence, second-claimant-class or new-terminal-disposition change to the spine; TLC/Apalache execution only if a protocol outgrows hand-rolled BFS
- **Cost:** low — measured ~0.6-1.5 s per exploration, ~2.5 s full both-variant run, zero dependencies; the store executor is the real build — estimate low band (seconds per run, no new dependency)
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Merge record:** #884 (INCUBATE) and #918 (WATCH) are the same model-checking question. #918's INCUBATE trigger — a successful abstraction of a real MAIstro subsystem with non-spurious counterexamples — is what #884's explicit-state checker produced (consumer-claim model; both historically real bug shapes rediscovered in BFS-minimal form; zero violations in the guarded variant). Neither record holds #884's graduation gate, guard-level/store-transaction conformance. One entry carries both leaves; #918's GRADUATE wording (bugs that, when fixed, reduce escape defects in representative workloads) is the stronger outer condition.
- **Artifacts:** `scripts/model_check_consumer_claim.py`, `tests/test_model_check_consumer_claim.py`, `formal/models/test_run_lease_fence.py`, `packages/maistro-rsi/tests/test_m8a_tlaplus_model_checking_research.py`
- **Sources:** `docs/research/884-tla-plus-model-checking-execution-concurrency.md`, `docs/research/918-concurrency-model-checking-tla-apalache.md`

#### `parser-fuzz-second-boundary` — Coverage-guided fuzzing of parser / untrusted-input boundaries

- **Leaves:** #896 (INCUBATE)
- **Target seam:** warden external-content parsing (the record's named next boundary); re-run against `inspect_manifest` and `import_gitagent` once the two routed escapes are fixed
- **Next evidence (trigger):** (1) a campaign against one additional boundary — warden external-content parsing — to show escapes unit tests do not: breadth beyond one boundary is what would justify shared infrastructure; (2) re-run the same campaigns against the fixed boundaries — a clean campaign becomes the periodic harness, fixes that collapse into ordinary unit cases shrink the residual value toward REJECT. Leg (2) waits on the owners; leg (1) is runnable now.
- **Graduate if:** the second boundary shows escapes unit tests miss and a clean campaign is reproducible after the fixes
- **Reject if:** the fixes collapse into ordinary unit cases and the second boundary shows no escapes beyond them
- **Reassess on:** the owning surfaces fix the two routed escapes (fail-closed `inspect_manifest` on deep structures; typed rejection for container corruption in `import_gitagent`)
- **Cost:** low — measured 0.25 s of campaign time for two escapes; deterministic and CI-cheap
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** two routed escapes -> extensions-manifest owner (M9-B2 #953) and agent-store owner; CI placement of a periodic campaign is undecided and not scheduled here
- **Artifacts:** `packages/maistro-core/tests/research/test_m8a15_fuzz_research.py`, `packages/maistro-core/tests/research/_fuzzlab.py`
- **Sources:** `docs/research/896-coverage-guided-fuzzing-parser-surfaces.md`

#### `workspace-noninterference-vocabulary` — Workspace noninterference property testing

- **Leaves:** #886 (WATCH)
- **Target seam:** engine-backed legs — DAG-run execution, retry/replay, cross-service task delegation — or the durable store legs, through `packages/hive-conductor/backend/tests/test_m8a6_workspace_noninterference_research.py`
- **Next evidence (trigger):** Extend the harness vocabulary to one engine-backed leg (DAG-run execution first) and re-run the cross-workspace noninterference property: these are the surfaces where a breach would be most damaging and scattered assertions weakest.
- **Graduate if:** the vocabulary covers the engine-backed legs and the property holds with pinpoint attribution (INCUBATE as a nightly-deep suite position); a breach found routes to the Workspace authority owner
- **Reject if:** product state moves to a shape where a normalized B-side projection cannot be formulated, or the exception list grows faster than the covered vocabulary
- **Reassess on:** any milestone touching the Workspace authority, the scoping owners (`authorized_workspace_ids`, `workspace_agents`, `OwnedStore`) or the delete cascade
- **Cost:** low — measured cheap and deterministic; estimate low band (seconds per run in the backend suite)
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Artifacts:** `packages/hive-conductor/backend/tests/test_m8a6_workspace_noninterference_research.py`
- **Sources:** `docs/research/886-workspace-noninterference.md`

#### `checkpoint-store-failpoint-replay` — Deterministic crash/failpoint matrix + replay/checkpoint equivalence on real histories

- **Leaves:** #883 (INCUBATE), #888 (INCUBATE)
- **Target seam:** the task checkpoint stream (`maistro.tasks.checkpoint`) and its `replay()` fold, plus the durable event log with its invocation rows; `TaskRunner.stop` / `_settle_cancelled`
- **Next evidence (trigger):** (1) extend the #883 failpoint lab to `tasks/checkpoint.py` and shutdown settlement; (2) #888 procedure steps 1-4: record representative live histories, replay each to canonical final state through the production seam and compare with the store's rows, inject crash windows at every durable-write boundary and replay from surviving state against the no-crash baseline, sweep checkpoint-at-every-prefix and the duplicate-delivery matrix with real leases; report holds/fails, defect counts, runtime at production sizes.
- **Graduate if:** a real recovery defect the existing suites miss (the runs owner may then gate the property suite — an owner decision), or a completed sweep with measured runtime and zero defects
- **Reject if:** live-store replays agree with store state everywhere the in-memory harness already agrees and the only findings remain the three recorded latent constraints, at material runtime cost
- **Reassess on:** production begins writing the currently-unwritten checkpoint kinds (notably `SPEND_UPDATE`) — re-measure before any replay-based spend feature ships
- **Cost:** medium — measured: the failpoint matrix is in-process and seconds-scale; live-history recording and the prefix sweep need the migrated PostgreSQL service — estimate medium band (minutes per sweep on the existing PG service)
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** promotion of the failpoint lab into `maistro.testing` is a two-merge grant/reachability decision for the architecture owners (graduation-transfer slice), not a queue item
- **Merge record:** #883 (failpoint matrix) names extending its lab to the checkpoint store (`tasks/checkpoint.py`) and shutdown settlement as its next step; #888 (replay equivalence) names a live-store crash-injection harness on real histories — crash windows at every durable-write boundary of the same checkpoint stream, replayed from surviving state and compared with the no-crash baseline. Same seam, same machinery: one entry carries both leaves, with each record's own REJECT/GRADUATE conditions kept.
- **Artifacts:** `packages/maistro-core/tests/failpoints`, `packages/maistro-core/tests/tasks/test_m8a8_replay_equivalence_research.py`
- **Sources:** `docs/testing/failpoint-matrix-evidence.md`, `docs/research/888-replay-checkpoint-equivalence.md`

#### `crosshair-replay-triage-canary` — CrossHair symbolic execution of pure invariants, with replay triage

- **Leaves:** #890 (INCUBATE)
- **Target seam:** pure Python invariants (policies, builders) under CrossHair — `packages/maistro-rsi/tests/test_m8a_crosshair_research.py` — plus a counterexample -> replay -> verdict wrapper for one real seam
- **Next evidence (trigger):** (1) a replay-triage wrapper and a bounded contract set for one real seam, run in CI for one release cycle with the false-positive rate measured on real PRs; (2) a reachability canary convention (a demonstrated `post: False`-style probe per contract) so vacuous greens are structurally impossible.
- **Graduate if:** the measured false-positive rate is low enough that findings need no manual triage and the canary convention holds for every contract
- **Reject if:** the false-positive rate stays at the measured one-in-four or the vacuous-miss class persists under the canary convention
- **Reassess on:** the two routed domain findings land (negative overage rate; the `/30.0` daily-budget rate, #1205)
- **Cost:** medium — measured ~7 s per run, one dev dependency; the release-cycle evidence is duration, not compute — estimate medium band
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** `compute_effective_cost` paid-overage invariant for negative overage rates -> router/scarcity owner; `/30.0` daily-budget rate test -> quota owner (#1205) — routed, not fixed in M8
- **Artifacts:** `packages/maistro-rsi/tests/test_m8a_crosshair_research.py`
- **Sources:** `docs/research/890-crosshair-symbolic-execution-pure-invariants.md`

#### `execution-lifecycle-noderun-attempt-clock` — Hypothesis state machines over the execution lifecycle

- **Leaves:** #881 (INCUBATE)
- **Target seam:** `NodeRun`/`Attempt` transitions, the reclaim sweep (`reclaim_expired_attempts`), lease renewal and `recovered_attempt` parking on the canonical spine; SQLite backend for cross-store conformance (`formal/models/test_execution_lifecycle_state.py`)
- **Next evidence (trigger):** Extend the PgRunStore lifecycle state machine with a clock-controlling rule set (lease TTLs, reclaim sweep, renewal, parking — the record's 'most plausible' home of a real sequencing defect) and model NodeRun/Attempt; run the same model against the SQLite backend as the spine conformance suite parametrizes; survive one nightly soak at `MAISTRO_FORMAL_PG_EXAMPLES` in the low hundreds (the nightly is wired at this head).
- **Graduate if:** a real sequencing defect found by the clock-aware model, or the NodeRun/Attempt model holds across the nightly soak with a defect-finding yield observed
- **Reject if:** the extended model holds with zero yield across a soak window while its maintenance (lifecycle-table coupling, clock rules) exceeds the formal-suite budget
- **Reassess on:** each nightly formal-conformance run (`MAISTRO_FORMAL_PG_EXAMPLES=200`); any lifecycle-table change
- **Cost:** medium — measured 34.2 s at 200 examples on the nightly profile (13.5 s at 60); the NodeRun/Attempt + clock extension multiplies state — estimate medium band (a few minutes nightly, under the 60-minute job budget)
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Artifacts:** `formal/models/test_execution_lifecycle_state.py`
- **Sources:** `docs/research/881-execution-lifecycle-state-machines.md`

#### `pg-race-harness-multiprocess-leg` — Real PostgreSQL race/invariant testing

- **Leaves:** #887 (INCUBATE)
- **Target seam:** `PgRunStore` claim writes (`maistro.runs.consumer_claim`), invocation terminal exclusion, cursor fencing and event-log ordering under true multi-process actors (`packages/maistro-core/tests/runs/test_m8a7_pg_race_harness.py`)
- **Next evidence (trigger):** A true multi-process leg (subprocess actors) closing the 'process-like' gap for the read-none window witness, plus a PG 14/16 matrix leg for version sensitivity; fold the witness helpers into the shared test spine only if a third suite needs them.
- **Graduate if:** the multi-process leg reproduces the duplicate-effect class across processes and new durable seams land with one independent-session race each (the incubation pattern)
- **Reject if:** the multi-process leg shows only what the shared-loop races already catch, at the maintenance cost of a standing multi-actor framework per seam
- **Reassess on:** every new FOR UPDATE / upsert guard on a durable seam; a PostgreSQL major-version bump
- **Cost:** medium — measured ~2.3 s CI on a migrated PostgreSQL (3/3 mutations detected); subprocess actors and a version matrix multiply the service legs — estimate medium band
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** none recorded by the record.
- **Artifacts:** `packages/maistro-core/tests/runs/test_m8a7_pg_race_harness.py`
- **Sources:** `docs/research/887-postgresql-concurrency-race-harness.md`

#### `critical-zone-mutation-second-zone` — Critical-zone mutation-testing policy

- **Leaves:** #894 (INCUBATE)
- **Target seam:** scheduler admission idempotency or Invocation retry protection (selected via `classify_zone`) under the cosmic-ray procedure with generation-time exclusion of annotation/identity equivalents (`packages/maistro-rsi/tests/test_m8a14_critical_zone_mutation_research.py`)
- **Next evidence (trigger):** The record's five-step procedure: select the next zone with `classify_zone`; exclude annotation/identity equivalents at generation time so triage sees only meaningful mutants; run the same cosmic-ray procedure and classify survivors with the taxonomy; move actionable survivors to zero with zone-owner issues and hold the zone at zero for one milestone.
- **Graduate if:** a standing critical-zone job catches or kills a real regression at <= 30 min/night
- **Reject if:** the second zone's actionable yield is dominated by equivalents even after exclusion (the WATCH trigger: the approach does not generalize beyond authorization-shaped code), or does not justify triage ownership
- **Reassess on:** each nightly mutation run on the second zone; a triage owner standing up
- **Cost:** high — measured 4 minutes of compute for one zone (19 actionable findings vs 58% equivalent noise under a broad policy); the <= 30 min/night bar is the graduation budget — estimate high band; `mutation-nightly.yml` now runs on hosted runners, triage is a human cost
- **Readiness:** runnable
- **Proposal:** **follow-up-leaf** — a bounded experiment a future research epic should carry as a new leaf.
- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, no CI job and no promotion.
- **Owner routing (routed findings, never the technique):** a standing critical-zone job and triage ownership are CI-capacity/owner decisions; this queue schedules only the one-off second-zone run and its survivor issues
- **Artifacts:** `packages/maistro-rsi/tests/test_m8a14_critical_zone_mutation_research.py`, `scripts/mutation_targets.py`, `scripts/mutation_pr_gate.py`
- **Sources:** `docs/research/894-critical-zone-mutation-strategy.md`

### Merges (duplicates removed)

- `model-checking-store-conformance` merges #884, #918: #884 (INCUBATE) and #918 (WATCH) are the same model-checking question. #918's INCUBATE trigger — a successful abstraction of a real MAIstro subsystem with non-spurious counterexamples — is what #884's explicit-state checker produced (consumer-claim model; both historically real bug shapes rediscovered in BFS-minimal form; zero violations in the guarded variant). Neither record holds #884's graduation gate, guard-level/store-transaction conformance. One entry carries both leaves; #918's GRADUATE wording (bugs that, when fixed, reduce escape defects in representative workloads) is the stronger outer condition.
- `checkpoint-store-failpoint-replay` merges #883, #888: #883 (failpoint matrix) names extending its lab to the checkpoint store (`tasks/checkpoint.py`) and shutdown settlement as its next step; #888 (replay equivalence) names a live-store crash-injection harness on real histories — crash windows at every durable-write boundary of the same checkpoint stream, replayed from surviving state and compared with the no-crash baseline. Same seam, same machinery: one entry carries both leaves, with each record's own REJECT/GRADUATE conditions kept.

### Exit proposals

- **Proposed for closure with no further M8 work (5 leaves: #885, #889, #892, #891, #897):** `differential-reference-model-close` (watch-by-default); `metamorphic-relations-close` (watch-by-default); `conformance-suites-close` (owner-handoff-complete); `z3-smt-close` (watch-by-default); `lean-kernel-close` (watch-by-default).
- **Justify a new follow-up leaf in a future research epic (10 leaves in 8 entries: #884, #918, #896, #886, #883, #888, #890, #881, #887, #894):** `model-checking-store-conformance`; `parser-fuzz-second-boundary`; `workspace-noninterference-vocabulary`; `checkpoint-store-failpoint-replay`; `crosshair-replay-triage-canary`; `execution-lifecycle-noderun-attempt-clock`; `pg-race-harness-multiprocess-leg`; `critical-zone-mutation-second-zone`.
- **Production adoption scheduled by any entry:** none. Every `adoption` is `None`; what the entries name under owner routing are routed defects and owner decisions, per the epic contract.

<!-- next-evidence-queue:end -->
## What this queue does not do

- It does not close, narrow or continue the epic — #879 decides that from
  the exit proposals above and the epic note's acceptance table.
- It does not schedule production adoption. Every entry's `adoption` is
  `None` by construction; the only routing channel an entry has is
  *owner routing* for defects the records already routed (epic contract
  item 7) and for decisions the records explicitly hand to owners. Where a
  record says "the owners may then gate this", the queue records that as the
  owner's option, never as a queued step.
- It does not change a disposition. Closing a leaf "WATCH-by-default" is a
  proposal for the epic's exit review; the record keeps its INCUBATE/WATCH
  verdict until a human changes it.
- It does not add a gate, ledger, grant, workflow or product code.

## Validation at this head

Executed in the slice lane (WSL, `uv sync --locked --extra dev` already
done), all from the repository root at `a2d6ae9cb1`:

- `PYTHONPATH=packages/maistro-evolve/src:packages/maistro-rsi/src uv run pytest
  packages/maistro-rsi/tests/test_m8a_next_evidence_queue.py -q` → **44 passed**
  (0.07 s): 17 disposition cross-checks (one per record), 5 blank-field
  refusals, and 22 contract cases covering the four acceptance criteria, the
  two merges, ranking determinism, path resolution of every citation, and the
  pin between this document and `render_queue`.
- Red/green for each acceptance test, by breaking the data and restoring it:
  dropping #918 from the merge → `leaves without a queue entry: #918`; splitting
  #884/#918 into two entries → the merge assertion fails; closing every leaf →
  `the queue must justify some follow-up leaves`; an entry with
  `adoption="nightly gate"` → refused at construction; a hand-swapped row order
  in the table above → the document pin fails.
- `PYTHONPATH=packages/maistro-evolve/src:packages/maistro-rsi/src uv run pytest
  packages/maistro-rsi/tests -x -q` → **2007 passed, 4 skipped** (122.6 s).
- `uv run ruff check .` → clean; `uv run ruff format --check .` → 5070 files
  already formatted.
- `uv run python scripts/check-doc-links.py` → every relative markdown link
  resolves.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-rsi/tests`
  → ok after recording `packages/maistro-rsi/tests: +44` in
  `docs/testing/inventory-notes/2973-m8a-next-evidence-queue.md`.

No gate, ledger, grant, workflow or product code changed; no GitHub mutation
was made. This queue is a handoff to #879's exit decision, not integration
approval or issue closure.
