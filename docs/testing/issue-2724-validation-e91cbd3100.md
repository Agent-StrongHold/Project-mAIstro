# #2724 — preserved merge repair and bounded validation

## Snapshot and actual repair

Assigned starting HEAD: `3acdcbfa3cdb53afec2eab5d5aecfb64ff42d0bd`.
Assigned develop base: `2d35c37280b87e0def8cc9729770f84c404cebfb`.
Job: `586936d4e0db45d9a07e489c709ac468`.

The supplied worktree was already merging that exact base, with three
unresolved files: ATTEMPT-RETRO.md, quality/reachability-baseline.json and
quality/stale-baseline-inventory.json. Worktree and index were backed up
outside the tree as `../incoming-2724.patch` and `../incoming-2724-index.patch`.
Completed that merge as **`e91cbd31007a337267359fc8d122905364e613c0`**.
No fetch, push, GitHub mutation or unrelated issue work was performed.

Incoming wallet implementation/tests and its existing inventory note were
preserved intact, not reimplemented. Both parent retros remain in git history
and the conflict patch; current retrospective records this attempt.
Ran the full provenance capture to resolve module-count/digest conflicts:
1635 modules, same 75 unreachable identities, all three provenance rows retained.
Against the assigned base the quality delta is the existing 24 retention rows
plus one module-count and one provenance-digest replacement. Against the first
merge parent, only count/digest change. No grants or vulture ledger edits.
This is merge reconciliation, not speculative baseline debt banking.

## Commands and outcomes

No driver `check-*.log` existed in the supplied job directory. All logs below
were produced by this worker there. `worker-results.txt` and
`merged-results.txt` preserve exact command lines and statuses.

Before merge commit, against the resolved working tree:

- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1195 reviewed identities = 1195 findings. No reproduced vulture defect.
- `uv run ruff check .`: exit 0; `uv run ruff format --check .`: exit 0, 8157 files.
- `uv run python scripts/capture-baseline-provenance.py --mode capture`, then `--mode verify`: exit 0; all three artifacts reproduced.
- `uv run pytest packages/maistro-core/tests/agents/test_wallet_balance.py packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -x -q`: 41 passed.
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match; incoming tests retain their existing inventory note. No new tests added this round.
- Incorrect initial `check-stale-baselines.py` invocation exited 2, requiring `--inventory`; corrected below, no gate weakened.

At committed merge candidate **e91cbd31007a337267359fc8d122905364e613c0**:

| Command | Actual result / job log |
| --- | --- |
| `uv run python scripts/check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` | exit 0, 3 artifacts; merged-stale.log |
| `uv run python scripts/check-reachability.py` | exit 0, 1635 modules/75 unreachable; merged-reachability.log |
| `uv run python scripts/check-external-interaction-certification.py --json` | exit 0, ADMISSIBLE 9/9, not certified; merged-certification.log |
| same script `--gate` | exit 1, ADMISSIBLE rather than CERTIFIED; merged-certification-strict.log |
| `uv run pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py -x -q` | 111 passed, 21 skipped; merged-interactions.log |
| `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed; merged-vectors.log |
| `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed; merged-hitl.log |

## Acceptance disposition

- **AC1:** local lifecycle/negative/composition tests above executed. Real-PG
  legs skipped this round, not borrowed from earlier SHA evidence. Deployed
  email invitation, both real providers, scoped UI and exact-effect signing
  lifecycle **UNVERIFIED**.
- **AC2:** executed local adversarial vectors and door tests above. Deployed
  provider/policy security certification **UNVERIFIED**. The vector pack's
  one documented reference-store xfail is not a passing production proof.
- **AC3:** internal HITL regression **169 passed** at the merged candidate.
- **AC4:** exact tested candidate published here. Candidate-pinned hosted CI
  and deployed positive/negative UAT **UNVERIFIED**. Strict gate exits 1;
  ADMISSIBLE is a source/composition preflight, not certification.
- **DoD:** merged/deployed production certification **UNVERIFIED**. No new
  execution or authorization authority was introduced. Read accepted
  ADR-081226-69ee and ADR-083026-6c72: shipped startup composes the PG invite
  store and ExternalCanonicalSettlement with the existing graph_run_store;
  the adapter forwards to settle_interaction. Adjacent composition tests
  execute in the interaction pack, but do not prove SQL or provider UAT.

**BLOCKED on external evidence**, not a guessed scanner repair. Owner must
supply hosted CI and deployed Entra AND Google lifecycle UAT at a reachable
candidate, then rerun real-PG legs and strict certification there. This report
and retrospective are documentation-only follow-up to the tested merge.
Progress: checked 1; certified 0; skipped issues 0; corrected invocation errors 1.
