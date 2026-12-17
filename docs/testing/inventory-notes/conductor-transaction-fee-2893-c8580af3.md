---
inventory-delta:
  packages/maistro-core/tests: +61
---

# conductor-transaction-fee-2893-c8580af3

Lane L2893, issue #2893 ([M3-F] Conductor transaction fee: every send/receive
through a maistro takes a cut to the system conductor wallet), implemented at
exact starting head `c8580af36f82d78cbc152863e49daeb70638d924` (develop base
`5fe850ae093d3792725f70eddd3b68a73a65ed61`). No `check-*.log` files exist in
the job directory, so every check below was executed first-party at the
working head.

## What landed (59 new tests, no removals)

**Fee policy + tariff — `packages/maistro-core/src/maistro/protocols/conductor_fee.py`
(new).** The owner's final three-tier decision (free in / mild up / larger
out, recorded on #2893, 2026-12-14) as engine-owned evidence: `FeeLeg` names
the nine legs of value movement (allocation, inbound earning, the three
deposit rails, consolidation hops, stable swap, provider spend, peer relay),
`LEG_TIERS` is the executable tier table, `ConductorFeeSchedule` carries a
conductor's own three rates (base + ppm per tier, validated: ppm capped at
the whole amount) with `fee_for` / `fee_for_leg` arithmetic floor-rounded to
the sat, and `advertisement()` is the node-info payload that makes the rates
and the legs' classification discoverable pre-commit. `price_with_outbound_fee`
composes the quota board's outbound price (provider cost + larger fee, #2891
folds it into its quote); `price_with_outbound_fee` plus the seam's
`fee_basis_sats` close the loop — the composed price settles to the
provider's exact invoice, so the conductor's cut never prices the fee itself.
Tests: `tests/protocols/test_conductor_fee_schedule.py` (18), including a
mutation check — flipping one `LEG_TIERS` entry fails three tests (executed,
then reverted).

**Seam — `ConductorFeeLedger` protocol + `FeeExceedsAmount` (same module).**
Declared only, in the coin-ledger/exchange posture: implementations are
commercial adapters (ADR-120826-2711 keeps money state out of this
repository; the boundary fitness gate still holds). The seam settles one
transfer with the conductor's cut taken to the system conductor wallet — a
first-class principal the receipt names — with `fee_key` idempotency per
ADR-100826-c0e1 / ADR-120826-2711 decision 6 (replay returns the original
receipt; `None` records unconditionally), `request_id` audit-only,
pass-through at cost as its own decomposition line, the single-user recycle
into channel liquidity (#2888), and refusal (nothing recorded) when the cut
plus pass-through exceeds the amount. Tests:
`tests/protocols/test_conductor_fee_conformance.py` (41), a conforming
in-memory reference adapter passing every rule plus twelve deliberately
broken adapters each failing exactly the rule it is named after, so the
suite cannot pass vacuously.

**Re-export — `protocols/__init__.py`.** The seam and schedule are part of
the DI surface like every other protocol.

## Scope reconciliation (issue text vs accepted ADR)

The issue's "takes a cut to the system conductor wallet" implies money state
in the engine; ADR-120826-2711 (accepted, blocking fitness gate) assigns
money movement to the commercial product. This slice therefore ships the
tier policy, the tariff arithmetic, the advertisement shape, the seam, and
the conformed contract; the settle ledger itself is the downstream adapter's,
porting the named rules the way Stronghold's ledger ports the coin contract.
The deposit rails themselves (#2888 Lightning, the fiat processor port) stay
with their own issues — only their fee rules (rail decomposition, at-cost
pass-through, published mild spread) are fixed here, because the owner
recorded them on #2893. No competing ledger, scheduler, or authority was
introduced; the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model
is untouched. The "quota board outbound price = provider cost + larger fee"
acceptance is proven at the composition boundary this head has (the schedule
arithmetic + `fee_basis_sats` settle closure); when #2891's exchange lands,
its `quote` is expected to source its fee leg from this schedule.

## Recorded quality-gate outcome (expected, campaign-normal)

- vulture (CI argv, per-identity ledger): **7 new identities**, all in the
  new protocol module and none with an in-repo production caller by design
  (commercial side) — `fee_for_leg`, `fee_schedule`, `settle_transfer`
  (methods; `core-public-api-surface`) and the protocol parameters
  `from_principal_id`, `to_principal_id`, `fee_key`, `pass_through_reason`
  (flagged under `pydantic-declarative-field` because the module declares a
  StrEnum). One identity was removed by pruning the redundant
  `tier_for_leg` before banking. Per lane prohibitions the ledger was not
  edited; these deltas need the standard grant-then-change round
  (`quality/vulture-baseline.json`), not a code change.
- radon: 124 → 124 C-or-worse blocks, 0 new / 0 stale.
- ruff check / ruff format --check: clean. mypy --strict (927 files): clean
  (after `uv sync --locked --extra dev --extra bootstrap` — the bare dev venv
  cannot resolve `maistro_bootstrap.cli`, which CI's `--all-extras` sync
  provides).
- promotion surface: ok (the protocol module stays out of the promotion
  closure). reachability: 1627 modules, 75 unreachable (no new entries — the
  module is imported by `protocols/__init__.py`, which production reaches).
- contract markers: OK. suite inventory: this note records the delta; the
  check passes.
- Targeted suites executed green: `tests/protocols/` (59 passed),
  `tests/fitness/` (101 passed, 2 xfailed — includes the commercial-ownership
  boundary gate over the new module), `tests/quota/ + tests/router/`
  (unaffected, re-run green).

## Verification round (2026-12-14, first-party at merge head `ff6b30e79012`)

The develop-sync round resolved the preserved `ATTEMPT-RETRO.md` conflict
(both incoming sides were other lanes' retros, kept in their own histories;
`ff6b30e79012` merges `origin/develop` `0d811a2355eb` — `git diff --numstat
origin/develop -- quality/` is empty, no ledger drift; branch diff vs develop
is exactly this PR's 6 files). Re-executed with CI's argv, all first-party:
ruff check/format clean; radon 124→124; suite inventory ok (21 suites, core
21154 incl. the +59 note); promotion surface ok; contract markers OK;
reachability 1627/75 unchanged; ratchet provenance 0 violations; direct
effects 49 sites dispositioned; `mypy --strict packages/maistro-core/src`
(927 files) and CI's cross-package mypy (1225 files) clean; merge markers and
cross-package imports ok. Suites: protocols 59 passed; coin-ledger
conformance 8 passed (sibling seam unaffected); cross-product parity 45 and
M1 golden baselines 9 passed on the merged tree. Vulture reproduces exactly
the 7 documented identities above. Two mutation checks executed and reverted:
`LEG_TIERS[ALLOCATION]` IN→OUT fails 3 schedule tests (policy table,
allocation-debits-zero, advertisement); dropping the fee from
`price_with_outbound_fee` fails 4 tests across both suites. The suite counts
above are unchanged — no test additions this round, delta stays +59.

## Salvage round (2026-12-14, first-party at merge head `8aab8ea7dc`)

Salvaged the prior attempt's uncommitted work (backed up to
`incoming-2893.patch` before anything else touched the tree) and committed it
as `998a814527` after validating it: (1) `MemoryConductorFeeLedger
.settle_transfer` replaces the falsy-coercion `fee_basis_sats or amount_sats`
with an explicit `None` check — an explicit `fee_basis_sats=0` (zero-cost
provider purchase behind a composed price) previously priced the *composed*
price, i.e. a fee on the fee; (2) new conformance rule
`zero-cost-spend-keeps-explicit-zero-basis`, executed first-hand against the
old coercion and failing there (fee 52 ≠ 50 on the loaded schedule), so it
is not vacuous; (3) `ConductorFeeSchedule.__post_init__` refuses a nonzero
`in_tier` — the contract's in legs debit zero whatever the schedule says, so
a schedule claiming otherwise is unrepresentable; no production constructor
outside the module/tests exists (grepped). The new rule adds 2 parametrized
node IDs (single-user + multi-user adapter), hence `+59 → +61`; every other
count in this note is unchanged. The develop sync block was also completed
this round: merged `origin/develop` `09ad85d61e` (epic-2889 planning docs),
resolving the single `ATTEMPT-RETRO.md` conflict per the house pattern (this
lane primary, other lanes' retros as appendices) → `8aab8ea7dc`; `git diff
--numstat origin/develop -- quality/` is empty (no ledger drift).
