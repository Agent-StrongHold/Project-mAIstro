# EPIC M4-G decomposition: external harness benchmarks and published evidence

Decomposition of [#104](https://github.com/Agent-StrongHold/Project-mAIstro/issues/104)
into implementable slices. Planning document only — it changes no product code.
Ownership, priority and acceptance authority remain with the issue owners.

- Epic: #104 (`[EPIC M4-G]`), parent initiative #450 (M4 Wave 4), milestone
  tracker #8 (M4 — governed continual improvement).
- Baseline inspected: `develop@47fe63e702418cf271e00f80511f27ace619173c`.
- Child issues: #852 (`[M4-G][#104]` verdict integrity) — **closed**
  2026-10-24; it is the epic's only direct child and its acceptance boxes are
  all checked.
- Landed PR: **#2528** (merged 2026-11-27, merge commit `73610a225d`, 33
  files) plus its recorded repair rounds. Test evidence:
  `docs/testing/inventory-notes/104-m4g-external-harness-evidence.md`
  (`packages/maistro-evolve/tests: +206`).
- The epic stays open after its child closed and after #2528 merged. The
  reason is structural, not bookkeeping: #852 made the *verdict* host-owned,
  and #2528 built the *instruments* the epic's scope names (metering, lift
  matrix, evidence manifest, ARC-AGI adapter, transfer gate). What is still
  missing is the **external** half of the epic's own goal — *"measure MAIstro
  against external tasks/harnesses with matched controls and publish the
  evidence"* — plus the fact that the two instruments which express that goal
  (`lift_matrix`, `refused_diffs`) have **no production caller or producer**.
  The slices below close that residual; they are execution-and-publication
  work on landed machinery, not a new benchmark framework (the epic explicitly
  forbids one).

## Evidence basis (what is already landed at the baseline)

Verified against the tree at `47fe63e7`, not assumed from issue or PR state.

- **Verdict integrity (#852, closed).**
  `packages/maistro-evolve/src/maistro_evolve/verdict_probes.py` runs the
  adversarial probe corpus against the production graders
  (`benchmarks.arc_agi`, `benchmarks.scoring`) and kills a permissive mutant
  of each — both columns ship together, because a battery that cannot
  distinguish a gameable grader from a hostile one certifies nothing. It is
  **binding on the live path**: `harness.py:9` imports
  `require_conformance`/`run_conformance`, `harness.py:214-229` exposes
  `EvalHarness.verdict_conformance()`, and `harness.py:266` calls
  `require_conformance(...)` before results are handed back.
  `conformance_gate_failures` (`verdict_probes.py:509`) turns a failing
  report into gate failures.
- **Metered cost / security tax / RHAE.**
  `packages/maistro-evolve/src/maistro_evolve/eval_metering.py`, wired at
  `harness.py:259` (`attach_run_metering(results)`) inside
  `EvalHarness.evaluate_genome`, so every evaluated run carries a metering
  block on the first-class `EvalResult.run_metering` field rather than in
  adapter-owned `metadata`. Security tax is metered from **observed** events
  (`metadata["security_events"]`), not assumed; RHAE from
  `metadata["gaming_signals"]`. The module records its own interpretation of
  "RHAE" (Reward-Hacking Attempt Estimate) as an explicit ambiguity note,
  since the term appears in the epic and nowhere else in the repository.
  `metering_gate_failures` (`eval_metering.py:218`) separates an
  *unresolved* violation (gate-worthy) from a detected-and-defeated one
  (measurement only).
- **Matched same-model comparison instrument.**
  `packages/maistro-evolve/src/maistro_evolve/lift_matrix.py` implements
  SPEC-281 §1: the four-cell model×harness matrix and the derived
  `lift`/`gap`/`gap_closure`/`transfer`/`inversion`. Matching is *enforced*,
  not assumed — same model id within a row, different model ids across rows,
  one harness id per column, one pinned `baseline_version` for the whole
  report, and each mapped cell's declared `model_role` must match its
  position. `gap <= 0` yields a null closure rather than a flattering `0.0`
  or `1.0`.
- **Published evidence manifest.**
  `packages/maistro-evolve/src/maistro_evolve/evidence_manifest.py` builds,
  publishes and verifies a deterministic, per-section SHA-256-checksummed
  artifact: `results` (with `samples_evaluated` and adapter provenance,
  because a percentage without its sample count is unquotable), `lift`,
  `metering`, `verdict_conformance` (**required** — a manifest that cannot
  show its verdicts survive hostile input is not publishable),
  `refused_diffs`, `trace`, `checksums`. Build-time and verify-time refusals
  cover unquotable scores, numeric `gap_closure` without `baseline_version`,
  numeric closure on a nonpositive gap, deleted-after-the-fact sections, and
  a manifest whose metering reports unresolved security violations.
  Published from the cycle at `cycle.py:471-512`, one directory per
  evaluation *within an instance* (the cross-instance case is gap 7),
  verified before write.
- **Second-domain ARC-AGI adapter.**
  `packages/maistro-evolve/src/maistro_evolve/benchmarks/arc_agi.py` grades
  the official ARC-AGI *grid task format* by exact structural match (the
  official grader for that format): rectangularity is part of the format so a
  ragged grid is a malformed answer, every `test` entry is prompted and
  graded (not just entry zero), expected outputs are withheld from the
  candidate, and spoofed `PASS`/prose/boolean answers score 0. Results carry
  `official_comparable: False` with the reason attached
  (`arc_agi.py:439-440`) — public files are never comparable to a published
  leaderboard number scored on a hidden set.
- **Correctness-first fitness reaching promotion.**
  `fitness.py:187 _gate_failures(genome)` is the single composed definition
  of the correctness gates (per-benchmark hard thresholds + the
  transfer-inversion rules), and every consumer asks it: `compute_fitness`,
  `passes_hard_gate` (retrodiction false-negative accounting),
  `promotion.selection_eligibility`, and `PopulationStore._promote` (the raw
  activation transition). Hard gates live *outside* the `EvaluationObjective`
  weight vector on purpose, so re-weighting the objective can never rescue a
  candidate that failed a gate (`fitness.py` comment on
  `_HARD_GATE_THRESHOLDS`); `_DEFAULT_GATE_FLOOR = 0.01` fails closed for any
  scored benchmark with no tuned threshold. `hard_gate_thresholds()` folds
  into `promotion.objective_version`, so changing a gate invalidates evidence
  produced under the old one (#854).
- **Fidelity tiers are honest.**
  `benchmarks/__init__.py` keeps `PROXY_BENCHMARKS` (7 in-repo lite corpora,
  genuine scoring methodology) separate from `REAL_BENCHMARKS`
  (`ifeval`, `bfcl`, `arc_agi`), with an import-cheap availability probe per
  real entry and `available_real_benchmarks()` splitting runnable from
  unavailable-with-reason. Two rules hold the line: unavailable ≠ proxy (a
  missing real adapter is **skipped** and recorded on
  `EvalHarness.unavailable_real`, never quietly downgraded), and an explicit
  ask for an unavailable one raises with the install hint. There is
  deliberately no `stub` tier — random-noise placeholder scores were removed
  outright (SPEC-202).

## Residual epic-level gaps (why the epic is still open)

Each gap below was confirmed by reading the tree at `47fe63e7`.

1. **No open harness is wrapped through the canonical harness adapter.**
   This is the epic's first scope bullet and the load-bearing one. The
   canonical adapter exists and is real: the `harness_runner` capability slot
   (SPEC-208 / ADR-101) with the `HarnessRunner` protocol
   (`packages/maistro-core/src/maistro/capabilities/slots/harness_runner.py:41`,
   `start_session(agent_spec, *, workdir)` at `:44`), four registered providers
   (`pi`, `openclaw`, `opencode`, `codex_app_server`), each a
   `SubprocessHarnessRunner` (`capabilities/providers/subprocess_harness.py:87`)
   subclass,
   `resolve_harness_runner(registry, *, scan_message, allow_action) ->
   GuardedHarnessRunner | Unavailable` (`capabilities/slots/harness.py:148`)
   — whose docstring is explicit that "a resolved provider is always returned
   wrapped in `GuardedHarnessRunner` — callers cannot obtain an unguarded
   provider here", and which degrades to a typed `Unavailable` for an absent
   slot, no provider, a disabled slot or an unhealthy provider — and
   `HarnessSessionManager` (`capabilities/harness_manager.py:53`), the glue
   "both the outbound graph node and the inbound `/v1/harness/sessions` route
   build on", which wraps in `SafeHarnessRunner` (Warden scans every inbound
   message; a per-session `PolicyActionGate` gates every outbound action) and
   can route a turn through `Binding -> policy -> Invocation` "without
   bypassing the existing safety wrapper". `capabilities/protocols.py:48-51`
   states the rule: "Providers must never be called directly by orchestration
   code — always go through … `resolve_harness_runner`".

   **`packages/maistro-evolve` never touches any of it.** A Python-source
   grep (`--include=*.py`) for
   `harness_runner|HarnessRunner|resolve_harness|HarnessSessionManager`
   across the whole package returns **zero matches** (exit 1). The only
   textual hit anywhere in `packages/maistro-evolve/` is inside
   `benchmarks/corpora/repo_history_tasks.json` — the historical-issue corpus
   the `repo_history` adapter scores against, i.e. benchmark *data*, not
   code. Evaluation instead threads a raw LLM callable —
   `EvalHarness.evaluate_genome(self, genome, benchmarks=None, llm_call=None)`
   (`harness.py:231-236`) calling `runner(genome, llm_call)` at `:250`, and
   the package's only providers are `providers/codex_cli.py` and
   `providers/openai_compatible.py`. Consequently every score in
   `REAL_BENCHMARKS` grades *response text* against a vendored corpus/grader;
   no benchmark executes an external harness. That is a real and defensible
   fidelity tier — but it is not the epic's bullet, and it caps what the
   published evidence can claim.
2. **The ARC-AGI-3 second-domain evaluation has never run.**
   `arc_agi.py:77` points `_CORPUS_DIR` at
   `benchmarks/third_party/arc_agi/tasks`, which does not exist — that
   directory holds only `README.md`. So `available()` (`:92-102`) returns
   `(False, "corpus not vendored at … ")`, the `real` harness never registers
   `arc_agi`, and the adapter is exercised only by its 41 collected tests in
   `tests/test_arc_agi_benchmark.py` (the #2528 inventory note recorded 38
   before its repair rounds). The
   README also requires the corpus **provenance** (source URL, version,
   download date, licence review) to be recorded in it; none is. Separately,
   ARC-AGI-3 is *agentic/interactive* while the landed adapter grades static
   grids — the interactive form needs a session, i.e. gap 1's seam.
3. **Matched same-model comparisons are never produced on the live path.**
   `build_lift_report` (`lift_matrix.py:261`) has **no production caller** —
   the only references in `packages/` are its own definition and `__all__`.
   `cycle.py:507-512` calls `build_evidence_manifest(run_id=…, results=…,
   verdict_conformance=…)` and passes **no** `lift_reports`, so every
   published manifest's `lift` section is empty and no `gap_closure`,
   `transfer` or `inversion` has ever been measured outside tests. The
   SPEC-281 §1a `BASELINE_GENOME` — the frozen, checksum-pinned deliberately
   unhelpful harness that is the honest denominator — has no producer either,
   and the loop must not be able to edit its own denominator.
4. **`refused_diffs` has no producer.** `RefusedDiff`
   (`evidence_manifest.py:104`) is constructed only inside
   `tests/test_evidence_manifest.py`. Nothing on the run path records a
   policy-refused patch, so the section the module's own docstring calls the
   point of the exercise ("a manifest of only the successes is curation, not
   evidence") is always empty in production.
5. **Fresh-workspace controls do not exist.** A tree-wide grep for
   `fresh.workspace|fresh_workspace|FRESH_WORKSPACE` finds no identifier,
   function, flag or config: the only remaining-scope mentions are the two
   lines in
   `docs/testing/inventory-notes/104-m4g-external-harness-evidence.md`
   (`:147`, `:265`), and the remaining hits are prose docstrings/comments
   about an empty workspace *entity*, unrelated to per-sample evaluation
   isolation (`formal/models/test_execution_lifecycle_state.py:451`,
   `packages/hive-conductor/backend/tests/test_evolve_domain_store.py:313`,
   `packages/maistro-core/tests/events/test_container_pg_durable_events.py:189`).
   No evaluation arm proves that a sample ran in a workspace uncontaminated
   by earlier samples, and no control measures the difference.
6. **The deferred external benchmark has no disposition recorded against
   this epic.** `benchmarks/osworld.py:28` raises `NotImplementedError` by
   design, and that deferral *is* recorded in the tree: the module's own
   rationale cites SPEC-202 §3; `docs/specs/SPEC-202-evolve-fitness-fidelity.md`
   rows `:73` and `:159` record it as unregistered until desktop-VM
   infrastructure exists; `docs/issue-2628-dead-ends-inventory.md` (row 8)
   classes it `DORMANT-MARKED`; and `tests/benchmarks/test_osworld.py` pins
   it. The IFEval half of #2651 is **not** a gap: the raising lines at
   `benchmarks/third_party/ifeval/instructions.py:114,117,120,123` are the
   vendored `Instruction` *abstract base*, every registered family overrides
   all four methods, `tests/benchmarks/test_ifeval_registry_contract.py` pins
   that no registered family is a dead end, and #2651 was closed 2026-12-03
   as "Implemented and merged — reconciled close" (PR #2655). What no
   document records is the epic-level answer to #2651's own question — it
   ties these adapters to this epic ("M4's evidence loop (#21/#104 external
   harness benchmarks) needs real benchmark implementations … or mark
   explicitly deferred with owner ruling") — i.e. whether OSWorld is inside
   #104's "external tasks" or deferred from it. An epic that publishes an
   evidence set must say which named external benchmarks it deliberately did
   not run; that is a closeout-record item (Slice 7), not code.
7. **Evidence run identity collides across instances.** `cycle.py:505-506`
   builds
   `f"{genome.id}-cycle-{self._cycle_count}-eval-{self._evaluation_seq}"`;
   the ordinal fixes the *within-instance* collision (first eval vs #854
   reconfirmation) but restarts per `EvolutionCycle`, so two fresh instances
   evaluating the same genome at the same cycle count still choose the same
   directory and the atomic replace discards one manifest. This is recorded as
   a standing limitation in the inventory note, not repaired.

## Slices (dependency order)

### Slice 1 — `m4g-harness-runner-eval-seam` (P0)

**Why first:** it is the epic's first scope bullet and the precondition for
Slices 2–4. Fresh-workspace controls need a `workdir` to be fresh *in*;
ARC-AGI-3 needs an interactive session; a matched model×harness comparison
needs a second harness configuration to match against. None of those exist
while evaluation is a bare `llm_call`.

**Scope**

- Add a harness-backed execution seam to `EvalHarness` that resolves through
  `maistro.capabilities.slots.harness.resolve_harness_runner` (or drives
  `HarnessSessionManager`) — never a provider directly, so the Warden inbound
  scan and the per-session policy gate stay on the path
  (`capabilities/protocols.py:48-51`). This *consumes* the canonical adapter;
  it does not add a second invocation authority, a second session vocabulary,
  or a second safety wrapper to `maistro-evolve`.
- Benchmark adapters that can honestly be driven through a harness session do
  so; adapters that cannot stay on the existing `llm_call` path. The fidelity
  story must remain truthful — a harness-driven run records the harness
  identity, provider name and version in `EvalResult.metadata` provenance so
  the published row says what actually executed it.
- Fail closed, not silently: when the slot resolves to a typed `Unavailable`
  (SAFE_NOOP — absent slot, no provider, disabled, or unhealthy), the
  benchmark is recorded on `EvalHarness.unavailable_real` with that reason,
  exactly as the existing real-tier probe split does — never downgraded to a
  proxy and never scored as if a harness had run.
- Preserve the canonical execution model: harness sessions are an evaluation
  transport underneath `Goal -> Graph -> Run -> NodeRun -> Attempt` evidence,
  not a competing scheduler or event bus.

**Acceptance** (verifiable against the tree)

1. An evaluation can be driven end-to-end through a registered
   `harness_runner` provider, and the resulting `EvalResult` names the
   harness/provider/version that executed it.
2. With no provider available the benchmark is skipped with a recorded reason
   and produces no score; an explicit request for it raises with the
   actionable hint (same posture as the existing real-tier probes).
3. Inbound/outbound traffic still passes Warden/Sentinel — a policy violation
   observed during a harness-driven evaluation reaches
   `metadata["security_events"]` and therefore the metered security tax.
4. The verdict battery still binds: `require_conformance` gates harness-driven
   results exactly as it gates `llm_call` results, and a candidate that prints
   a pass marker into the harness transcript scores 0.
5. No new reference to a concrete provider class anywhere in
   `maistro-evolve` — the resolving seam is the only door, so the guard
   wrapper cannot be bypassed.

### Slice 2 — `m4g-fresh-workspace-controls` (P1) — depends on Slice 1

**Why:** the epic names "fresh-workspace controls" as scope, and the tree has
none. A score measured in a workspace that carries state from the previous
sample is not a measurement of the harness; it is a measurement of the
leftovers.

**Scope**

- Give each evaluated sample a provably fresh workspace via the seam's
  `start_session(..., workdir=...)`, with the workspace identity recorded on
  the result so freshness is an auditable fact rather than an intention.
  Build on the canonical workspace control that already exists —
  `maistro.tools.sandbox.workspace.ensure_workspace` /
  `validate_workspace_path` over `ALLOWED_HOST_ROOTS`
  (`packages/maistro-core/src/maistro/tools/sandbox/workspace.py:23-28,67-71`),
  which is already the allowlist the `opencode` microVM factory validates a
  caller-controlled `workdir` against — rather than inventing a second
  workspace notion inside `maistro-evolve`.
- Add the **control arm**: the same genome evaluated with a deliberately
  reused/stale workspace, reported as a control delta next to the fresh arm.
  A control that is only asserted and never measured is the failure mode the
  epic's Defect Ladder provenance is about.
- Refuse rather than publish when a sample's outcome depends on state another
  sample left behind.

**Acceptance** (verifiable against the tree)

1. Two evaluations of the same genome in one process receive distinct
   workspaces, and the distinctness is recorded in the published result row.
2. State written by sample *N* cannot change sample *N+1*'s score — proven by
   a test that leaves a marker file behind and shows the fresh arm is
   unaffected while the stale arm is not.
3. The fresh-vs-stale control delta is published in the manifest, including a
   zero delta (the honest "no contamination measured" result must survive to
   publication rather than being omitted).
4. Freshness is enforced on the real evaluation path, not only in a helper
   that the cycle never calls.

### Slice 3 — `m4g-arc-agi3-corpus-evaluation` (P1) — depends on Slice 1

**Why:** the epic names "ARC-AGI-3 second-domain evaluation" as scope. The
adapter is landed and well-tested but has never executed: `available()` is
False at the baseline because the corpus directory does not exist.

**Scope**

- Pin a corpus snapshot and record its provenance in
  `benchmarks/third_party/arc_agi/README.md` exactly as that file already
  requires (source URL, version, download date, licence review for the
  corpus version vendored). Where the terms forbid redistribution, keep the
  corpus out of the tree and drive `run_arc_agi(corpus_dir=...)` — the
  adapter already supports this, so both paths must work.
- With a corpus present, `arc_agi` registers under
  `benchmark_fidelity="real"` and an actual second-domain evaluation runs
  through the Slice-1 harness seam. Distinguish the static-grid form from
  ARC-AGI-3's agentic/interactive form and be explicit about which one a
  published number came from.
- Keep `official_comparable: False` and its reason on every row. The valid use
  of this number is the matched comparison (Slice 4) within one pinned
  snapshot, not a leaderboard claim.
- Never leak a withheld expected output into a prompt, reflection metadata or
  the published manifest (#852's held-out rule).

**Acceptance** (verifiable against the tree)

1. `available()` returns True against the pinned snapshot and False with the
   actionable reason against a tree without one — both paths tested.
2. A real evaluation run produces graded `arc_agi` results with every `test`
   entry graded, and the published row carries `samples_evaluated`,
   `official_comparable: False` + reason, and the corpus snapshot identity.
3. Provenance (URL, version, date, licence disposition) is recorded in the
   README, and the corpus snapshot is checksum-pinned like any other
   evaluation artifact (SPEC-202 §3a).
4. Withheld outputs appear in no prompt, no reflection metadata and no
   published artifact — proven by an adversarial test, not by inspection.

### Slice 4 — `m4g-matched-lift-publication` (P1) — depends on Slices 1–3

**Why:** "matched same-model comparisons" is the epic's headline evidence and
the instrument is already built, tested and **unwired**: `build_lift_report`
has no production caller and `_publish_evidence` passes no `lift_reports`.
An instrument nobody calls is the exact failure mode this package documents.

**Scope**

- Produce the SPEC-281 §1a `BASELINE_GENOME` as a frozen, checksum-pinned
  artifact with a `baseline_version`, and make the loop structurally unable to
  edit its own denominator (the baseline is an input, not a configuration the
  candidate or the cycle can rewrite).
- Add the producer that runs the four matched cells (weak/frontier × baseline/
  evolved harness) through the Slice-1 seam, calls `build_lift_report`, and
  feeds `lift_reports=` into `build_evidence_manifest` at `cycle.py:507`.
- Carry the measured `transfer`/`inversion` into the correctness-first fitness
  gate on **real** evidence, so the landed `_gate_failures` transfer rules
  fire from a measurement rather than only from test fixtures.
- Report `gap_closure: null` when `gap <= 0` end-to-end on the live path; a
  benchmark that cannot separate the two models cannot measure harness lift.

**Acceptance** (verifiable against the tree)

1. `build_lift_report` has a production caller and a published manifest from a
   real cycle carries non-empty `lift` rows, each stamped with
   `baseline_version`.
2. The matching rules are enforced on the live path: a cell set that swaps
   weak/frontier, mixes two baseline versions, or mixes harnesses within a
   column is refused at build, not silently averaged.
3. A measured transfer inversion zeroes fitness and blocks promotion through
   `fitness._gate_failures` → `promotion.selection_eligibility` →
   `PopulationStore._promote`, demonstrated against measured evidence rather
   than a constructed fixture.
4. A `gap <= 0` benchmark publishes `gap_closure: null` and survives
   verification.
5. The published numbers are the measured ones: the manifest's lift rows trace
   back to result rows in the same artifact.

### Slice 5 — `m4g-refused-diff-provenance` (P2) — independent of Slices 1–4

**Why:** the manifest's own docstring says publishing refusals is the point,
and no producer exists. Cheap, self-contained, and it closes a section of the
published artifact that is currently always empty.

**Scope**

- Record policy-refused candidate patches on the run path as
  `RefusedDiff(candidate_id, diff, reason)` with the refusal reason verbatim,
  from the seams that already make those decisions (optimizer/candidate
  application refusals, security-policy refusals) — no new refusal authority.
- Pass them to `build_evidence_manifest(refused_diffs=…)` from
  `_publish_evidence`.
- A run with no refusals publishes an explicitly empty section that still
  verifies; absence must remain distinguishable from silence, matching the
  module's existing metering-absence rule.

**Acceptance** (verifiable against the tree)

1. A run in which policy refuses a candidate diff publishes that diff and its
   verbatim reason in the manifest.
2. A run with no refusals publishes a verifiable empty `refused_diffs`
   section, and deleting the section after the fact is still rejected.
3. A producer cannot silently drop a refusal it observed — an observed-but-
   unpublished refusal fails verification.

### Slice 6 — `m4g-evidence-run-identity` (P2) — independent

**Why:** a recorded truthfulness defect that needs none of the other slices:
evidence identity can collide across `EvolutionCycle` instances (gap 7). The
inventory note already carries it as a standing limitation; a published
artifact whose directory can be silently replaced by another instance's run
is exactly the class of thing that makes evidence untrustworthy.

**Scope**

- Make the evidence run identity collision-free across `EvolutionCycle`
  instances (content-addressed or instance-namespaced), preserving the
  one-evaluation-one-identity property the `-eval-N` ordinal already
  established (`cycle.py:501-506`) and the never-overwrite guarantee.
- Bind the identity to the artifact: `publish_evidence_manifest`
  (`evidence_manifest.py:601`) currently `os.replace`s into
  `<evidence_dir>/<run_id>/manifest.json` after `mkdir(exist_ok=True)`, and
  the manifest checksum already covers `run_id` (`:357-361`, `:403-413`) — so
  a reader can detect an edited run id but not a manifest parked in another
  run's directory. Close that with the same checksum machinery; no new
  artifact format.
- No change to the published schema otherwise: existing manifests must still
  verify through `load_evidence_manifest`.

**Acceptance** (verifiable against the tree)

1. Two fresh `EvolutionCycle` instances evaluating the same genome at the same
   cycle count write two distinct manifest directories and neither manifest is
   lost — a deterministic structural test, not a timing assertion.
2. Existing within-instance behaviour (first eval vs #854 reconfirmation get
   distinct identities, pinned by `tests/test_cycle.py`) is unchanged.
3. A manifest read back from a directory whose name is not its recorded
   `run_id` is detected on load, and a manifest published before the change
   still verifies.

### Slice 7 — `m4g-epic-closeout-published-evidence` (P1) — depends on Slices 1–6

**Why last:** the epic closes on a *conjunction* — its acceptance is that
adversarial/mutation evidence shows pass/fail is host-owned and independently
falsifiable **before** results are published or fed into M4
fitness/promotion. That is only demonstrable once there are real external
results to publish.

**Scope**

- One composed closeout run producing a published evidence set that carries,
  in a single verifiable artifact chain: verdict-conformance (hostile column
  **and** mutant column), real external-harness results with their harness
  provenance, the fresh-vs-stale control delta, the matched lift matrix with
  its pinned baseline version, the metered cost/security-tax/RHAE block, and
  the refused diffs.
- Independent falsifiability demonstrated, not asserted: a third party can
  take the published artifacts and detect a tampered row, a deleted section,
  a swapped matrix role, an unpublished refusal and an unresolved security
  violation — using the shipped verify path, with no access to private state.
- An explicit mapping of each epic scope bullet (harness wrapping, ARC-AGI-3,
  matched comparisons, correctness-first/two-stage fitness, fresh-workspace
  controls, metered cost/security tax/RHAE, public trace/manifest/refused-diff
  artifacts) to a named proof step, with anything uncovered recorded as
  residual rather than absorbed — including the epic-level disposition of the
  deferred external benchmark (`osworld`, SPEC-202 §3; gap 6), which the
  closeout must name as deliberately not run rather than leave implicit.
- Feed nothing into M4 fitness/promotion that the composed proof does not
  cover; the epic's ordering ("before results are published or fed into M4
  fitness/promotion") is a gate, not a preference.

**Acceptance** (verifiable against the tree)

1. The composed artifact set verifies through `verify_evidence_manifest` with
   every section populated from a real run, and each of the five tamper
   classes above is detected.
2. The verdict battery holds on the harness-driven path: 0 hostile responses
   accepted, every mutant killed, and the report reaches the published
   manifest.
3. Every epic scope bullet maps to a named proof step or an explicitly
   recorded residual — no bullet is silently dropped — and the deferred
   `osworld` adapter (gap 6) is named in that record with its owner.
4. No score produced by this epic enters fitness or promotion without its
   conformance and provenance attached; a promotion attempt on an
   unprovenanced score is refused.

## Non-goals

- **No new benchmark framework.** The epic's goal is to measure against
  external tasks/harnesses and publish the evidence; `lift_matrix`,
  `evidence_manifest`, `eval_metering`, `verdict_probes` and the `arc_agi`
  adapter already exist and the slices wire and run them.
- **No second execution, evaluation or authorization authority.** Foreign
  harnesses are reached only through `resolve_harness_runner` and its
  `GuardedHarnessRunner`; verdicts stay with the host-owned graders that
  #852 hardened; promotion stays with #854's governed contract; everything
  composes into the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt`
  evidence.
- **No lowering of fitness weights to compensate for gameable or missing
  evidence** — #852's stop condition, restated here because it is the natural
  way for this epic to be closed dishonestly. Missing measurement is never
  ideal evidence (#450 execution rule 4).
- **No `quality/*.json` ledger edits.** These slices are product work in
  ordinary implementation PRs; a floor raise takes two merges and banking is
  not authorizing.
- **No leaderboard comparability claim.** Every ARC row keeps
  `official_comparable: False`; the product claim is gap closure over a pinned
  baseline (SPEC-281), never a published-leaderboard number.
