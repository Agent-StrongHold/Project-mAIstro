# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1)

## What I tried
- Salvaged the conflicted merge left by two rate-limited attempts: `git merge 0d811a2355`
  (develop's WIP run-scoped-approval commit) was mid-merge with one conflict, `ATTEMPT-RETRO.md`
  (three-way: decomposition-lane base / this lane / L2886 lane). Resolved by keeping this lane's
  retro (each lane overwrites that scratch file; L2886's retro stays durable in develop history)
  and committed the sync as `f000e8c2e2`.
- Reproduced the failed CI job "Quality / Acceptance state" end-to-end: dedicated pgvector/pg18
  container (port 55500), `uv sync --locked --all-extras`, `uv pip install -e
  packages/maistro-evolve`, age present, `uv run alembic upgrade head` → 076, then
  `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 09ad85d61ee...`.
- Ran the rest of the battery: ruff check/format, check-adr-index, adr-status-language
  (+provenance), citation-status (+provenance), check-ratchet-provenance (all ledgers 0→0),
  check-backlog-consistency, check-doc-links (0 broken), maistro-registry lint --strict
  (0 err/0 warn), tools/lint_lifecycle.py, check-vulture-baseline.py with CI's exact args
  (1195→1195, exit 0), check-suite-inventory (21 suites match).
- Traced the failure to its mechanism: `design_coverage()` in
  `scripts/check_ac_state_impl.py:843` (denominator = taken ADRs), the regression compare
  `_compare(_lowered(bound.counters, effective_floors), totals)`, and
  `scripts/ratchet_provenance.py:600 load_authorizations` (grants read at base only).

## What worked
- Merge salvage: tree clean at `f000e8c2e2`, develop `0d811a2355` synced; provenance gates pass
  on the merged tree (base resolves to `0d811a2355eb`, candidate `f000e8c2e269`, all 0→0).
- The AC-test half of quality-acceptance PASSES: "passing rung measured: yes",
  ticked-but-unproven 0, acceptance/chain/decision mandates all OK — exactly one counter fails.
- Root cause pinned by arithmetic: 46.1598 × 170/171 = 45.8899 — ADR-027 Deferred→Accepted adds
  exactly one taken decision (SPEC-018's criteria unexecuted → fraction 0) to the denominator.
- Suite inventory after the merge: 21 suites match (the L2886 +4 tests are covered by the note
  that arrived with `0d811a2355`). Vulture ledger (the lane's named repair surface) is green.

## What didn't
- The named gate cannot be fixed in-branch: floors fold by `max` over base notes
  (`scripts/ac_state_notes.py:198 fold()`; the 46.1598 note is auto-2315-*.json), notes are read
  at the base, and grants are read at the base too — `ratchet_provenance.py:616`: "a new grant
  does not take effect in the change that introduces it". No bank/note/grant edit on this branch
  can lower the floor. The lane's only ledger exception (vulture) needed no amendment: 1195→1195.
- `gh run view --log` produced no lines (no auth/network); the local reproduction is
  deterministic and matches the CI tail (exit 1) at both `c870f0f` (base `5fe850ae09`) and
  `f000e8c2e2` (base `0d811a2355eb`).

## What might work next
- SUPERVISOR (house precedent, two-merge rule): land a grant-only PR to develop —
  `chore(quality): authorize design_coverage fall to measured 45.8899 (two-merge rule)` — adding
  under `"ac-state"` in `quality/ratchet-authorizations.json`:
  `"design_coverage@45.8899": {"owner": "@BlakeMatthews-dev", "issue": "#2888", "reason":
  "ADR-027 Deferred→Accepted (owner decision 2026-12-14) adds one taken decision whose SPEC-018
  criteria are unexecuted; denominator 170→171, measured 46.1598→45.8899; slice 1 is docs-only
  by its own AC"}`. Precedents: `6c739f054f` (#2145), `e8793477ec` (#1853).
- After the grant lands on develop, re-evaluate this branch unchanged: the regression floor
  lowers to 45.8899 = measured → quality-acceptance passes (exact target lowers with the grant).
  Banking a note is optional — it folds under the 46.1598 max and changes nothing.
- Then slice 2 (`lightning-seed-derivation-path`) per prior retros: `lightning_node
  m/44'/9002'/0'` + `lightning_hot m/44'/9002'/1'` into `_PATHS`, `"9002'"` into
  `_SECP256K1_COIN_TYPES` (`packages/maistro-core/src/maistro/identity/_crypto.py`).
