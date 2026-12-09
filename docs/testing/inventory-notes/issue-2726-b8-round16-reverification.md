---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2726 round 16 — independent re-verification at 81baf71246 (no code change)

## Role and scope

Verifier/writer round at exact starting head `81baf71246aa7521453fc0b36ee77f35f1314853`
(round-15 tip, worktree clean). No driver check logs were supplied for this job;
every result below was re-executed at the candidate by this round. No tree edit
was made beyond this note. develop base unchanged: `origin/develop` =
`1b989adf31feb4e4420a410d6edbe161f629254b` after `git fetch origin`, so the
round-15 BLOCKED is confirmed **not** a sync conflict and not resolvable by a
merge this round.

## Prior claims re-verified in code (not trusted)

- AC2 defect site confirmed by reading
  `packages/maistro-core/src/maistro/adoption/service.py` (acceptance path):
  `get_decision` -> `_gate_acceptance` (calls
  `provisioner.provision_trial_account`) -> `save_decision` with no
  pre-provision claim or lease between read and save, so concurrent acceptances
  of one `settlement_id` both provision.
- AC3 divergence confirmed at
  `packages/maistro-core/src/maistro/referral/qualification.py:580-582`:
  `month_completed` is forced false on early termination, matching the
  round-14 xfail pin against Proposed ADR-120826-5aba (D2), not yet ratified.
- AC4 seam confirmed at
  `packages/maistro-server/src/maistro_server/api/adoption.py`:
  `get_account_provisioner` defaults to `None` (fail-closed 503) and
  `promotion_mode` is caller-supplied on `SettlementRegistration`; there is no
  tenant-policy authority (#2716 open).
- AC1 seam confirmed: `evaluate_referral_qualification`
  (`packages/maistro-core/src/maistro/referral/qualification.py:614`) is
  consumed by tests and re-exports only; no production settlement consumer
  exists (B7 #2723 open).
- Lane production surface unchanged: the only production diff vs develop is
  the two-line wiring of `LoggingConversionEventSink()` into
  `get_adoption_service` (privacy-safe HTTP funnel facts).

## Validation executed this round

- `uv run pytest packages/maistro-core/tests/fitness/
  packages/maistro-server/tests/api/test_adoption_b8_certification.py -q`
  -> **89 passed, 5 xfailed** (strict xfails intact).
- Same selection with `--runxfail -q` -> **5 failed, 25 passed**: the three
  AC2 duplicate-provisioning reproductions (concurrent acceptances, shared
  durable record authority, lost-response replay), the AC3 mid-cycle
  cancellation divergence, and the readiness gate. Identical to the round-15
  reproduction; nothing was weakened or silenced.
- `uv run ruff check .` -> clean; `uv run ruff format --check .` -> clean.
- `uv run python scripts/check-contract-markers.py`,
  `scripts/check-doc-links.py`, `scripts/check-reachability.py`,
  `scripts/check-merge-markers.py`, `scripts/check-suite-inventory.py`,
  `scripts/check-test-duplicates.py` -> all OK (21 suites match the recorded
  inventory; no byte-identical tests).
- Ledger drift check: `git diff --numstat origin/develop...HEAD -- quality/`
  is empty; `quality/vulture-baseline.json` and the other ledgers are
  untouched by this branch.

## Verdict

**BLOCKED at candidate `81baf71246aa7521453fc0b36ee77f35f1314853`** — the
same four open engine-side dependencies as round 15 (B4 #2716 tenant-policy
authority, B7 #2723 settlement/ledger, the B2 #2715 migration, D1 #2708
ratification), plus Stronghold-owned money movement per Proposed
ADR-120826-2711 for the realized-cost half of AC5. No in-lane repair exists:
the branch itself is gate-green with honest strict xfails, and the missing
evidence lives on production paths those dependency issues own. Verdict is an
evidence handoff for the orchestrator, not integration approval.
