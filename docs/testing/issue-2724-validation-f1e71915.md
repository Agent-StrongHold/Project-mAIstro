# Issue #2724 — salvaged merge validation (job f1e71915)

## Frozen scope and preservation

Assigned start `7916d79c98d95c6d7ea2a5c450d71ee153132032`, base and pending
MERGE_HEAD `b186f8b8f5846073278919dffdf5c220fbb86a3e`. Only issue #2724 is
processed. Found an existing merge with three conflicts, not a clean tree.
Saved the incoming diff outside the worktree at
`/home/dev/Git/wt/incoming-2724-f1e719.patch`. All staged develop changes are
preserved. Historical retros are available in both merge parents and that patch.
No fetch, push, GitHub mutation, or new feature work.

The conflict in generated reachability metadata is caused by combining this
branch's production modules with develop's `stacked_run_decisions.py`.
Resolved the conflict to parseable input, then ran the full provenance producer:
`uv run python scripts/capture-baseline-provenance.py --mode capture`.
`--mode verify` passes. Module count is now 1636; unreachable identities are
unchanged. All three provenance rows remain; only count and digest change.
This is a generated merge-conflict reconciliation, not a debt allowance or grant.

## Fresh executed results

- `uv run ruff check .`: passed.
- `uv run ruff format --check .`: passed, 8164 files.
- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: passed, 1195 reviewed identities / 1195 findings. No vulture repair or ledger amendment warranted.

## Evidence limits

The supplied job directory contains no `check-*.log`; driver results are unavailable.
The captured issue body requires deployed email → Entra AND Google verification →
scoped UI → policy-required signing → canonical response and continuation.
Local tests cannot substitute for deployed provider UAT or hosted CI at the merged
candidate. No certification claim is made. `issue-2724-certification-evidence.json`
remains `exit_ready=false`, `candidate_sha=null`, `claims={}`.

- Certification default: exit 0, ADMISSIBLE landed=9/9. Strict `--gate`: exit 1 (not CERTIFIED), expected and not waived.
- `uv run pytest tests/test_external_interaction_production_vectors_2724.py tests/test_external_interaction_certification.py -x -q`: 188 passed, 1 xfailed (reference-store reconstruction limitation; not production certification).
- `uv run pytest packages/hive-conductor/backend/tests/test_stacked_run_decisions.py packages/maistro-core/tests/fleet_comms tests/test_capture_baseline_provenance.py -x -q`: 143 passed, validating the preserved incoming merge and producer.

These tests ran on the resolved merged worktree while HEAD still named the starting commit; the gate's printed candidate is therefore the starting SHA, NOT an assertion that the merge was committed or certified. Further checks are recorded after the merge checkpoint. No new tests added; incoming test changes already carry `inventory-notes/2885-stacked-run-decisions.md` (+16).
