# ATTEMPT-RETRO — #2892 paid-work marketplace lane (L2892): develop sync + first behavioural repair

## What I tried
- Snapshot: one item — issue #2892 at `auto-2892-2892-paid-work-marketplace-customers-pay`, start `4f89c67911` (clean). Prior job `cbf93a16` died at model dispatch (402 OpenRouter credits) before doing anything; the 4 "no-artifact" cycles are provider deaths, not wrong work.
- One `git fetch origin develop`: origin/develop `a2d6ae9cb11` (= dispatch base). Merged its 41 commits (#2923/#3088/#3107/#3155). Conflicts: `ATTEMPT-RETRO.md` (kept ours), `quality/stale-baseline-inventory.json` (took develop's — #3090 dropped `derived_from_commit`; branch never edited a ledger: `git log origin/develop..HEAD -- quality/vulture-baseline.json quality/ratchet-authorizations.json` is empty). Merge `b8154b81d5`.
- Read the gate rather than the retro: `scripts/ratchet_provenance.py::load_authorizations` (line 600) reads grants from the merge-base by design ("a new grant does not take effect in the change that introduces it"). The vulture blocker is structural; no in-branch path exists. Not re-attempted.
- Read all 1874 lines of `maistro/marketplace/{models,service}.py` + tests looking for evidence-based defects instead of re-running the same battery.
- **Found and fixed one**: `dispute_delivery` never wrote `disputes_lost` (`record_dispute_lost` had zero callers in src — one of the 14 "unused" identities). Test written first: `test_dispute_records_a_dispute_lost_while_a_plain_rejection_does_not` → failed `assert 0 == 1` on the unfixed tree; fix in `_record_strike(..., disputed=True)`; 37/37 pass. Inventory delta +36→+37, round log appended. Commit `48eac8245c`.
- Both #2884 gates went red on the merge (branch's classified `check-reachability.py` beside develop's re-captured baseline). Repaired via the gate's own prescribed `capture-baseline-provenance.py --mode capture`: one field (`inputs_sha256`), artifact `sha256` unchanged.
- Battery at `48eac8245c`, CI-exact argv, `RATCHET_BASE_REV=origin/develop`; logs copied to the job dir as `check-*.log`.

## What worked
- pytest marketplace 37 + commercial-boundary 5 = **42 passed**; the six AC-mapped tests pass by name (`check-pytest-marketplace.log`).
- `ruff check .` / `format --check .` exit 0 (5073 files); `mypy --strict packages/maistro-core/src` clean (991 files).
- suite inventory ok (21 suites, +37 absorbed); ratchet provenance (59 consumers); shipped-surface `--require-clean`; reachability 1693/78; dispositions 29 groups; backlog; stale-baselines + provenance verify (post-capture) → all exit 0.
- maistro-core wheel imports bare from a clean venv (76 checks, `maistro.marketplace` on `CORE_PUBLIC_SURFACE`, auto-merged with develop's `decisions`/`workshop`).
- Ledger discipline: `git diff --numstat origin/develop HEAD -- quality/` = exactly 1 row (provenance re-capture); grant files byte-identical to develop.

## What didn't
- Vulture, CI-exact: exit 1 — "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." Now **1256 → 1301 (+45)**: 24 pydantic, 6 dataclass, 13 core-public-api (was 14; `record_dispute_lost` is read in src now), 2 protocol port. `origin/develop:quality/ratchet-authorizations.json` has zero marketplace rows; deps #2888/#2890/#2891 still open, so no process entry point can compose `create_marketplace_service` yet. AC1–AC4 stay library-seam-verified (fakes), end-to-end UNVERIFIED.

## What might work next
- Owner: land a `chore(quality): authorize the marketplace landing (grant-first, #2892)` PR on develop with the 45 identities (precedent: #3088/#3093/#2922 grant-first PRs). Then this branch runs `--update` once and the gate goes green.
- Next worker: more evidence-based reads of `service.py` beat re-running the battery. Candidates I noted but did not change (scope/trust-boundary): `settle_to_user` has no caller-identity check (anyone can force consolidation); a no-capability bounty is acceptable under any `owner_user_id` because `get_capabilities` returns `[]` for both "delegated nothing" and "not your maistro" — the #2890 resolver must make that distinction.
- Do not: in-branch `--update`, delete public surface, add a second money ledger, or wire a fake adapter at a process entry point.
