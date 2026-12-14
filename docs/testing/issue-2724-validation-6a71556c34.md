# Issue #2724 — round re-verification at `6a71556c34`: the standing upstream hold reproduces exactly, plus one battery-reproduction trap documented

**Verdict: still BLOCKED, on the same two upstream prerequisites. Not integration
approval.** Tested tree: `6a71556c342ead90e01ef8607b5e27f7107953ac` (the lane head,
entered clean — no salvage, no prior-round debris). Job:
`5f0d8054e0bb4f80a86ead887447b910`. No driver `check-*.log` was shipped with this
job; every number below was executed fresh by this writer against this tree in
this round.

## Incoming block re-diagnosed live

* `git fetch origin develop` → `origin/develop` = `47fe63e702418cf271e00f80511f27ace619173c`
  (unmoved), lane **100 ahead / 0 behind**, merge-base = develop tip. The incoming
  BLOCKED is therefore **not a sync conflict**; no develop merge is required.
* Dispatch snapshot captured 2026-12-09T18:53Z: all nine prerequisites
  (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721, #2722) **open**;
  26 open PRs with **no** A2/A8 implementing PR; `linked_pr_heads` empty; timeline
  cross-references name only issues (#2703 epic, #2503 governance, #2722 A9);
  comments after 18:02Z are bot progress markers only. Issue #2724 open, no
  closure evidence posted.

## Blocker sites re-read first-hand at this SHA

* `packages/maistro-server/src/maistro_server/api/interactions.py` — the external
  identity is a **self-asserted** `X-External-Identity` header
  (`EXTERNAL_IDENTITY_HEADER`, line 63; docstrings at 357; header reads at 361/404
  regions). `grep -rn authenticate_external_principal packages/*/src/` → **zero
  matches**: A2's verified-principal path is not wired anywhere in the tree.
* `packages/maistro-server/src/maistro_server/main.py` (gateway composition) —
  `interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
  remains the shipped composition, and `grep -rn "class .*InteractionInviteStore"
  packages/*/src/` finds the protocol (`store.py:34`) and the single in-memory
  implementation (`store.py:106`) only. No durable `InteractionInviteStore`
  implementation exists; the atomicity requirement pinned by
  `TestAC1DurableStoreRaceRequirement` at the previous round stands unchanged.

## Battery re-executed fresh (all recorded numbers reproduced)

| Step | Outcome |
| --- | --- |
| `check-external-interaction-certification.py --json` (report) | exit 0, **ADMISSIBLE**, `landed=9/9`, `missing=none`, `certified=False`, sha `6a71556c342e` |
| `check-external-interaction-certification.py --gate` | **exit 1** (no claim made; ledger `exit_ready: false`, `claims: {}`) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **310 passed, 4 xfailed** — identical to the previous round's record |
| `...::TestUnverifiedContactBoundary --runxfail` | exit 1, **2 failed** (copied-contact GET 200 / settle 201, forged control 404) |
| `...::TestInviteReconstructionBoundary --runxfail` | exit 1, **1 failed** (outstanding invite 404 after fresh invite 200) |
| `...::TestAC1DurableStoreRaceRequirement --runxfail` | exit 1, **1 failed** (durable-store double-spend requirement on A8) |
| AC3 set: durable_runs + interactions + gateway 2719 + approval pin + fail-closed verdict | **1074 passed, 76 skipped, 4 xfailed** |
| Real-PG settlement replicas (`MAISTRO_REQUIRE_PG_LEGS=1` + `MAISTRO_TEST_PG_DSN`, container `maistro-test-2721-pg`, `127.0.0.1:5434/maistro_test_2721`) | **12 passed, 0 skipped** |
| `ruff check .` / `ruff format --check .` | pass / **7956 files** already formatted |
| `check-suite-inventory.py`, `check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`, `check-test-duplicates.py`, `check-contract-markers.py` | all pass (21 suites match) |
| `git diff --numstat origin/develop -- quality/` | **empty** — vulture/radon/grant ledgers untouched vs develop and merge-base |

## New observation: the PG leg silently skips without its DSN

Reproducing the recorded battery with only `MAISTRO_REQUIRE_PG_LEGS=1` set —
without `MAISTRO_TEST_PG_DSN` — yields **exit 0 with `12 skipped` in 0.84s**
(`test_pg_external_settlement_replicas.py` skips at module level unless the DSN
names a migrated database). A hurried reader can misread that skip as a battery
pass, exactly the "passed for the wrong reason" shape the verification rules
warn about. This round first hit that skip, diagnosed it (the DSN, not the
require-legs flag, is the gating variable), and re-ran with
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721`
to obtain the genuine **12 passed / 0 skipped** recorded above. The prior round's
battery table already showed both variables; this note makes the trap explicit so
a future reproduction cannot bank a skip as evidence. No source change was made
for this — the module docstring already states the requirement; the trap is in
the reader, not the test.

## Acceptance criteria, restated against this round's evidence

* **AC1** — `no_account_required`, `replay`, `race`, `revoked_link`,
  `forwarded_link` covered by executed passing nodes; `restart` and
  `independent_branch_progress` remain blocked on #2721's durable store and
  canonical graph continuation (no implementation in the tree).
* **AC2** — `cross_tenant`, `payload_change`, `wrong_identity`, `scanner_get`,
  `malicious_input`, CSRF refusal pass; `weak_factor` blocked on #2706 verified
  principals (#2706 has zero wired authentication entry points) + #2712
  assurance; `cancellation` end-to-end blocked on #2721.
* **AC3** — internal HITL regression green as recorded: **1074 / 76 / 4**.
* **AC4** — exact tested SHA published in this note; hosted CI/UAT evidence still
  UNVERIFIED: producing it requires a GitHub mutation or a deployed
  Entra/Google test bed, both outside this lane's authority.
* **DoD** — gate reports `certified=False`, `--gate` exit 1, `exit_ready: false`,
  `claims: {}`; no production source, scheduler, store or authorization path
  changed; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model untouched;
  `quality/` untouched. Certification remains refused on evidence, not on
  composition.
