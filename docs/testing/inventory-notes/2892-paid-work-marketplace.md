---
inventory-delta:
  packages/maistro-core/tests: +37
---

# #2892 paid-work marketplace

Adds `packages/maistro-core/tests/marketplace/test_marketplace.py` (37 nodes) for the
paid-work marketplace (#2892). develop carries no marketplace tests, so the suite grows by
the whole file; the escrow-ledger conformance copy the first attempt added under
`tests/agents/` is not carried forward (the engine ships no second money ledger,
ADR-120826-2711), so there is no compensating removal to record.

What the 36 cover, against the issue's four acceptance criteria and the owner's rule that a
customer buys labor, not authority:

- **AC1** list → accept under cap → escrow → attested release → *both balances reflect it*:
  `test_release_credits_maistro_and_owner_balances` asserts the maistro's and its user's
  balances as reported by the Lightning adapter (the user's is a superset of its maistros'),
  with inbound free (gross whole) recorded as settlement evidence.
- **AC2** cap refusal whatever the price: `..._insufficient_cap_fails`,
  `..._price_irrelevant_if_cap_missing`, `..._under_an_owner_who_did_not_delegate_is_refused`,
  and the structural guard `..._has_no_capability_injection_parameter` (the first attempt let
  the acceptor supply its own capabilities).
- **AC3** rejected delivery returns escrow and records a strike: `..._refunds_escrow_and_records_strike`,
  `test_dispute_delivery_refunds_and_records_strike`; the reputation half of the dispute
  path is pinned by `test_dispute_records_a_dispute_lost_while_a_plain_rejection_does_not`
  (both outcomes refund and count toward the refund rate; only the dispute writes
  `disputes_lost` — the field was dead in the service until this round).
- **AC4** bench score from the Lightning key: `test_bench_score_resolvable_from_lightning_key`.

## Verification boundary (fresh writer check)

These are **library-seam tests**, not production integration evidence. Money movement,
owner-wallet nesting, delegation, Phantom verification and bench lookup are supplied
by test fakes. No module in the repo imports `maistro.marketplace` from a process
entry point; by ADR-120826-2711 the concrete money/verification adapters live with
the one commercial ledger outside this repo (an earlier in-repo `EscrowLedger` was
removed as a second money ledger), and the runtime consumers are the epic #2889
slices the issue depends on (#2888 Lightning node, #2890 BIP-322 delegation, #2891
demand-side settle ledger). The three marketplace modules are therefore classified
as inactive contract leaves in `scripts/check-reachability.py` per the #1893/#2625/
#2718 precedent (closest siblings: the referral and entitlement leaves), and
`check-reachability-provenance.py` passes at the trusted 75-unreachable state
(75 unreachable of 1628 modules, base 330ca84812 — the #2898 stale-baseline
gate landed on develop between rounds and added two production modules without
moving the unreachable count). Re-validated at head 05c15d56e8 and again after
merging origin/develop (330ca84812, #2898) at the sync merge: ruff check/format clean, and
`check-ratchet-provenance.py`, `check-shipped-surface-truth.py --require-clean`,
`check-suite-inventory.py` (+36 delta, 21 suites), `check-reachability.py`,
`check-reachability-dispositions.py`, the provenance variant (RATCHET_BASE_REV=
origin/develop) and `check-backlog-consistency.py` all exit 0. Consequently
AC1–AC4 remain
verified at the engine's identity/evidence authority only, not end-to-end; passing
these tests does not prove customers can use a deployed marketplace. The vulture
ratchet still reports 46 new identities — gate-verbatim categories at this head:
24 pydantic-declarative-field (`models.py` enum members and accepted/
attestation/reputation fields), 6 dataclass-declarative-field (`service.py`
settlement/verification locals `from_key`, `to_key`, `wallet_key`,
`expected_hash`), 14 core-public-api-surface (the service's public
bounty/escrow/reputation methods), 2 protocol-and-adapter-port
(`owner_balance_covers_maistro`, `net_sats`) — 1195 reviewed → 1241 findings —
that only a reviewed, develop-first grant can authorize (two-merge rule).
Re-checked this round: `origin/develop` has moved to `330ca84812` (#2898
stale-baseline gate, merged in-tree) and its `quality/vulture-baseline.json` /
`quality/ratchet-authorizations.json` still carry **no grant for these 46
identities** (the only ledger row matching "marketplace" is the old
`skills/marketplace.py::uninstall`), so the grant prerequisite is current, not
stale; the full row list regenerates with CI's exact arguments
(`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
'*/third_party/*'`). Production adapter composition and integration evidence are
still required;
any integration must preserve canonical Goal/Graph/Run/NodeRun/Attempt execution
and must not introduce a second money ledger or authorization authority.

## Round log — 2026-12-15 verification+sync round (head 05c15d56e8 + develop sync)

- Job dir held no `check-*.log` files (4th round); this run re-executed every
gate with CI-exact argv and wrote the logs into the job directory itself.
- Pre-merge at 05c15d56e8: 134 passed (36 marketplace + 98 adjacent skills/
design-loop), ruff clean, `check-ratchet-provenance.py` OK (56 consumers),
`check-vulture-baseline.py` exit 1 with the identical 46-identity signature
(1195 → 1241; categories as corrected in commit 05c15d56e8).
- `git fetch origin`: origin/develop moved `09ad85d61e` → `330ca84812` (#2898
stale-baseline gate from #2884); verified develop's quality ledgers carry no
grant for the 46 marketplace identities (see above). Merged origin/develop
into the branch; sole conflict `ATTEMPT-RETRO.md` resolved with the round
retrospective; no code conflicts.
- **New gate caught real debt, repaired by its sanctioned path**: on the merged
tree both #2884 gates failed — `check-stale-baselines.py` and
`capture-baseline-provenance.py --mode verify` reported
`quality/reachability-baseline.json: stale since 78980f73d2 —
scripts/check-reachability.py`, because the #2892 classification commit
(37624f70b5) changed that derivation path without a re-baseline. Repaired by
running the real derivation (`capture-baseline-provenance.py --mode capture`):
`quality/reachability-baseline.json` bytes are **unchanged** (the walk output
already matched the committed ledger) and the tool rewrote exactly one
provenance field in `quality/stale-baseline-inventory.json`
(`derived_from_commit`: `78980f73d2…` → `37624f70b5…`, recomputed from git
history). No hand edits to any generated surface.
- Post-merge battery at the sync merge: 190 passed (134 prior + #2884's 56 new
gate tests), `ruff check .`/`format --check .` clean, `check-reachability.py`
(75/1628), `-dispositions` (28 groups), provenance variant with
`RATCHET_BASE_REV=origin/develop` (330ca84812, no candidate-approved
expansion), `check-ratchet-provenance.py` (60 consumers),
`check-shipped-surface-truth.py --require-clean`, `check-suite-inventory.py`
(21 suites match; develop's +37 delta absorbed additively, no regeneration),
`check-backlog-consistency.py`, and both #2884 gates now exit 0. Vulture still
exit 1 with the unchanged 46-identity signature — the only red gate, owned by
the outstanding develop-first grant.

## Fresh focused validation — job 1c623b2493c2401fba870d3f1c6506f8

At starting head `712075fcf1`, re-executed rather than trusting prior claims:

- `uv run ruff check .` and `uv run ruff format --check .`: exit 0.
- `uv run pytest packages/maistro-core/tests/marketplace packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -x -q`:
  **41 passed** (36 marketplace, 5 commercial-boundary), one dependency deprecation warning.
- `check-suite-inventory.py`: exit 0, 21 suites; no tests added this round,
  so the existing +36 delta is unchanged.
- `check-reachability.py`: exit 0, **75/1628 unreachable**. Searching all
  `packages/**/*.py` for `maistro.marketplace` / `create_marketplace_service`
  finds only this package and its tests, not production composition.
- CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`: exit 1, **1195 reviewed → 1241 findings**,
  "New Vulture debt is not authorized by the trusted base. Running --update
  in this branch cannot authorize it; land a reviewed grant first."
- `check-ratchet-provenance.py`, `check-shipped-surface-truth.py`, and
  `check-reachability-dispositions.py`: exit 0.
- `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`:
  exit 0, all 3 artifacts unchanged. Initial invocation without the required
  `--inventory` failed with argparse exit 2; corrected to the workflow arguments.
- Driver logs were absent; fresh command logs are saved under the job directory.

**ADR status correction:** ADR-027 is **Deferred**, and ADR-120826-2711 is
**Proposed**, not an accepted authorization to implement or to narrow #2892's
acceptance. Its commercial split remains useful boundary context; the accepted
ADR-019 product-agnostic split and the executed commercial-boundary fitness tests
must still be preserved. The prior library-only implementation does not release
any of the issue's four production acceptance criteria. All four remain
**UNVERIFIED end-to-end**: AC1 money/balances use `FakeLightningClient`, AC2
uses `DelegatingCapabilityResolver`, AC3 refund/strike uses fake money and
in-memory evidence, and AC4 uses `FixedBenchResolver` (production default
returns `None`). No external adapter or deployed customer evidence was supplied.
No quality ledger/grant was edited; this round records the blocker instead of
repeating an unauthorized rebaseline or inventing production authority.

## Independent re-verification — job ac6f1fa9722b4c5b8589c8189534b9c8

At the same head `b1f4a2b80c` (tree unchanged since the round above; the driver
supplied no `check-*.log` files, so every claim was re-executed from scratch
rather than trusted, logs saved under that job directory):

- `uv run pytest packages/maistro-core/tests/marketplace -v` → **36 passed**;
  `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -v`
  → **5 passed**. The four AC-named tests each pass by name in the verbose log.
- `uv run ruff check .` / `uv run ruff format --check .` → exit 0 (8034 files).
- `check-suite-inventory.py` → 21 suites match; **no tests changed this round,
  so the `+36` delta above is unchanged** and the front-matter is not edited.
- `check-reachability.py` → 75/1628; `-dispositions` → 28 groups; the
  provenance variant `RATCHET_BASE_REV=origin/develop check-reachability-provenance.py`
  → no candidate-approved expansion; `check-ratchet-provenance.py` → 60
  consumers; `check-shipped-surface-truth.py --require-clean`,
  `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`,
  and `check-backlog-consistency.py` → all exit 0.
- CI-exact vulture gate → **exit 1, unchanged signature**: 1195 reviewed → 1241
  findings. `git fetch origin` confirms origin/develop has **not moved off
  330ca84812** and `origin/develop:quality/ratchet-authorizations.json` contains
  **zero marketplace rows** — the 46-identity grant still must land develop-side
  first (two-merge rule); nothing in-tree can authorize it.
- ADR status re-checked at source: `docs/adr/ADR-027-lightning-federation.md`
  line 6 declares `status: Deferred` — the correction above stands.
- Boundary suite re-read for meaningfulness: it is adversarial, not cosmetic —
  `test_commercial_detector_catches_a_planted_graph_import` and
  `test_money_ledger_detector_catches_a_planted_implementation` prove the gates
  catch planted violations, not just that the happy tree is clean.

Nothing else changed: no test, source, ledger, or baseline edit was made.

## Focused validation round — job 3bf12d8d7e5448f2bdccbb0ae846c260

At the unchanged branch head `f328fe387a` (`git fetch origin`: origin/develop still
`330ca84812`, zero marketplace grant rows), re-executed rather than trusted:

- `ruff check .` / `ruff format --check .`: exit 0; **36 marketplace + 5 boundary tests
  pass**; the four AC-named tests pass by name fresh.
- CI-exact `uv run mypy --strict packages/maistro-core/src` (quality.yml:2967): **clean,
  929 source files** — a gate prior rounds had not run.
- Wheel surface: `uv build --package maistro-core --wheel` + `verify-wheel-imports.py
  --dist dist/ --only maistro-core --mode bare` → **74 checks pass**; the registered
  `maistro.marketplace` public surface imports from a clean no-extras venv.
- All remaining gates exit 0: suite inventory (+36 delta, no test change), reachability
  (75/1628), dispositions, stale-baselines, provenance verify, suite-inventory. CI-exact
  vulture exit 1, **identical 1195 → 1241 signature**. Driver logs were absent again;
  fresh command logs saved under this job directory.
- No test, source, ledger, or baseline edit this round; `inventory-delta` unchanged (+36).

## Additional library coverage

## Focused validation round — job 4d3b438b9ea2414a9f1317f031f02809

At the unchanged branch head `bed95947da` (fresh `git fetch origin`: origin/develop still
`330ca84812` — the 46-identity vulture grant has **not** landed; `quality/vulture-baseline.json`
still carries zero marketplace rows), every gate was re-executed fresh at this head; driver
`check-*.log` files were absent from the job directory again, so all logs below are fresh runs
saved under that job directory:

- `ruff check .` / `ruff format --check .`: exit 0. Targeted pytest (`packages/maistro-core/tests/marketplace`
  + `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py`): **41 passed**.
- AC→test mapping re-read at this head, not trusted from prior rounds: AC1 `test_accept_bounty_with_sufficient_cap_succeeds`
  (:254, HTLC-funded escrow, sats leave the customer) + `test_release_credits_maistro_and_owner_balances`
  (:381, both balances read back from the adapter, HTLC consumed, reputation recorded);
  AC2 :282/:292/:300/:309/:315 (cap refusal whatever the price, no capability-injection parameter,
  fail-closed default resolvers); AC3 :482/:508 (escrow returned in full, strike recorded with
  reason/customer/escrow, refund_rate 1.0); AC4 :596 (bench score from the Lightning key,
  unknown → None, recorded score wins).
- Gates exit 0: suite inventory (21 suites), reachability (75/1628), dispositions (28 groups),
  stale-baselines, provenance verify, ratchet provenance, shipped-surface truth (`--require-clean`),
  `mypy --strict packages/maistro-core/src` (929 files), wheel surface (`uv build --package
  maistro-core --wheel` + `verify-wheel-imports.py --dist dist/ --only maistro-core --mode bare`,
  74 checks).
- CI-exact vulture (`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`, `RATCHET_BASE_REV=origin/develop`) exit 1 with the **identical
  1195 → 1241 signature**: 24 pydantic-declarative-field, 6 dataclass-declarative-field,
  14 core-public-api-surface, 2 protocol-and-adapter-port — all in `maistro.marketplace`.
  The blocker remains develop-side (reviewed grant), which is out of scope for this lane by
  the no-ledger-edit prohibition; no in-branch repair exists that does not delete the
  deliverable's public surface or fake production wiring.
- No test, source, ledger, or baseline edit this round; `inventory-delta` unchanged (+36).

Plus the holes the first attempt left: the maistro cannot release its own escrow
(`test_maistro_cannot_release_its_own_escrow`), Phantom fails closed at release
(`test_phantom_failing_delivery_cannot_be_released`, `..._rechecked_at_release...`), first
valid wins and the escrow is state-guarded, the preimage is not derivable from the public
agreement id, per-job consolidation applies only the mild tier once
(`test_settle_to_user_applies_mild_consolidation_fee_once_per_job`), and
`test_marketplace_ships_no_money_ledger` keeps the module free of `charge_usage` and stored
balance state. Fakes for the money and verification seams live in the test module, not in `src`.

## Develop-sync round — job 2156f4bbf5784d05b22e48ccb0b18f09 (merge 24ea73a400)

`git fetch origin` moved `origin/develop` `330ca84812` → `2d35c37280` (#2905
Per-Principal Balance & CoinLedger Integration — the #2889 balance-model slice:
`protocols/coins.py` +`211`, new `types/wallet.py`, wallet/coin-ledger suites, and a
re-captured `quality/reachability-baseline.json` 1628→1629 modules). The new commit
was merged into this branch (sole conflict `ATTEMPT-RETRO.md`, own-primary +
appendix; `quality/stale-baseline-inventory.json` auto-merged — this branch's
`derived_from_commit: 37624f70b5` plus develop's new artifact `sha256`, and
`git diff --numstat origin/develop HEAD -- quality/` shows exactly that one row, so
no ledger row was lost). No test, source or ledger edit was made this round; the
`inventory-delta` above is unchanged (+36).

Fresh battery at merged head `24ea73a400` (CI-exact argv, `RATCHET_BASE_REV=origin/develop`):

- `ruff check .` / `ruff format --check .` → exit 0 (8038 files formatted).
- pytest marketplace + commercial-boundary + #2905's wallet/coin-ledger suites →
  **82 passed** — the merged tree keeps the marketplace package and the expanded
  CoinLedger protocol simultaneously green; `test_marketplace_ships_no_money_ledger`
  and the boundary detector tests still pass alongside #2905's real
  `PrincipalBalance` protocol work.
- The nine AC-mapped tests pass by name (verbose log): AC1
  `test_accept_bounty_with_sufficient_cap_succeeds` +
  `test_release_credits_maistro_and_owner_balances`; AC2 `..._insufficient_cap_fails`,
  `..._price_irrelevant_if_cap_missing`, `..._did_not_delegate_is_refused`,
  `..._has_no_capability_injection_parameter`; AC3
  `test_verify_invalid_delivery_refunds_escrow_and_records_strike`,
  `test_dispute_delivery_refunds_and_records_strike`; AC4
  `test_bench_score_resolvable_from_lightning_key`.
- Gates exit 0: suite inventory (21 suites), reachability (75/1629 — the count
  moved with develop's +1 module, unreachable multiset unchanged), dispositions
  (28 groups), reachability provenance (no candidate-approved expansion),
  ratchet provenance (60 consumers), shipped-surface truth (`--require-clean`),
  stale-baselines (3 artifacts) and `capture-baseline-provenance.py --mode verify`
  (the merged provenance row reproduces its derivation — the auto-merged field
  combination is real, not hand-shaped), backlog consistency, and
  `mypy --strict packages/maistro-core/src` (clean, 930 files — +1 for
  `types/wallet.py`), wheel surface (`verify-wheel-imports.py --mode bare`).
- CI-exact vulture → exit 1, **identical 1195 → 1241 signature** (24
  pydantic-declarative-field, 6 dataclass-declarative-field, 14
  core-public-api-surface, 2 protocol-and-adapter-port — all `maistro.marketplace`):
  "New Vulture debt is not authorized by the trusted base. Running --update in this
  branch cannot authorize it; land a reviewed grant first." The merge base moved to
  `2d35c37280` and its `quality/ratchet-authorizations.json` still carries **zero
  marketplace rows** (grep count 0), so the grant prerequisite is current: it must
  land develop-side (two-merge rule) before this branch can go green. AC1–AC4
  remain library-seam-verified only, end-to-end UNVERIFIED pending the #2888/
  #2890/#2891 adapter composition.

## Develop-sync round — job 99a0fc678d43479c89d5c5abab6f03ba (merge b186f8b8f5)

The immediately preceding job (7765742b13d34221b6f7b36556d6d6ed) died at model
dispatch (provider 429) and performed no work; this round re-derived all evidence
freshly. `git fetch origin` moved `origin/develop` `2d35c37280` → `b186f8b8f5`
(#2901 stacked dependent-Run decisions: hive-conductor attention routes/services
+ `stacked_run_decisions.py`, `fleet_comms/decision_store.py`, 20 new
`shipped-surface-truth.json` rows, `reachability-baseline.json`
`_generated_from` 1629→1630, a `tests/test_capture_baseline_provenance.py`
extension). The commit was merged into this branch (sole conflict
`ATTEMPT-RETRO.md` — both lanes keep their own retro; ours retained and rewritten
for this round; `quality/stale-baseline-inventory.json` auto-merged again into
this branch's `derived_from_commit: 37624f70b5` plus develop's artifact
`sha256`, and `git diff --numstat origin/develop HEAD -- quality/` shows exactly
that one row — no ledger row lost). No test, source or ledger edit was made this
round; the `inventory-delta` above is unchanged (+36).

Fresh battery at merged head `5f8906af46` (CI-exact argv):

- `ruff check .` / `ruff format --check .` → exit 0 (8041 files — +3 from the
  merged develop code).
- pytest marketplace suite → **36 passed**; marketplace + skills marketplace →
  **66 passed**; #2905 wallet + commercial-boundary/fitness suites → **48
  passed**; the merged-in `tests/test_capture_baseline_provenance.py` → **37
  passed**; the 10 AC-mapped/structural tests pass by name (`-k` selection over
  release-credits, insufficient-cap, price-irrelevant, did-not-delegate,
  no-capability-injection, invalid-delivery-refunds, dispute-refunds,
  bench-score, adapters-required, ships-no-money-ledger).
- Gates exit 0: reachability (75/1630 — develop's +1 module, unreachable
  multiset unchanged), dispositions (28 groups), ratchet provenance (60
  consumers), shipped-surface truth (`--require-clean`), stale-baselines (3
  artifacts), suite inventory (21 suites), backlog consistency,
  `capture-baseline-provenance.py --mode verify` (the auto-merged provenance row
  still reproduces its real derivation), `mypy --strict packages/maistro-core/src`
  (clean, 930 files), and the wheel gate run with CI's exact two steps (per-
  package `uv build "$p" --out-dir dist/` loop → 12 wheels;
  `verify-wheel-imports.py --dist dist/ --python 3.12` → all import from a clean
  venv, with `maistro.marketplace` on `CORE_PUBLIC_SURFACE`).
- CI-exact vulture (`packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'`) → exit 1, **identical 1195 → 1241 signature** (+46: 24
  pydantic-declarative-field, 6 dataclass-declarative-field, 14
  core-public-api-surface, 2 protocol-and-adapter-port, all `maistro.marketplace`).
  `origin/develop` at `b186f8b8f5` still carries no grant for these identities —
  its `quality/vulture-baseline.json` is untouched by the new commit (only the
  legacy `skills/marketplace.py::uninstall` row matches "marketplace") and
  `quality/ratchet-authorizations.json` has zero marketplace rows — so the
  blocker remains exactly the develop-side 46-identity grant (two-merge rule).
  AC1–AC4 remain library-seam-verified only, end-to-end UNVERIFIED pending the
  #2888/#2890/#2891 adapter composition.

## Repair round — job 11eb46f2532c4235affa05f0f63c8a83 (develop sync a2d6ae9cb11 + one behavioural fix)

- `git fetch origin develop`: origin/develop `a2d6ae9cb11` (unchanged since dispatch);
  merged it (41 commits incl. #2923/#3088/#3107/#3155). Conflicts: `ATTEMPT-RETRO.md`
  (kept this lane's), `quality/stale-baseline-inventory.json` (took develop's side —
  #3090 dropped `derived_from_commit`; the branch never edited a ledger). `quality/` is
  byte-identical to develop after the merge; `scripts/check-reachability.py` kept the
  branch's marketplace classification.
- **Fix (evidence-based, found by reading the service, not a scanner):**
  `dispute_delivery` never wrote `disputes_lost` — `ReputationRecord.record_dispute_lost`
  existed but no service path called it, so a maistro losing every dispute showed
  `disputes_lost == 0` on its credit rating. `_record_strike` now takes `disputed=True`
  from the dispute path and applies `record_dispute_lost()` after `record_rejection()`
  (both outcomes refund, so both count toward the refund rate; only the dispute is a
  dispute lost). New test `test_dispute_records_a_dispute_lost_while_a_plain_rejection_does_not`
  runs both paths and pins the difference; it **failed at `assert 0 == 1` on the unfixed
  tree** and passes after the fix. Delta +36 → +37.
- Battery at the merged tree (CI-exact argv, `RATCHET_BASE_REV=origin/develop`): pytest
  marketplace 37 + commercial-boundary 5 = 42 passed; `ruff check .` / `format --check .`
  (5073 files) exit 0; `mypy --strict packages/maistro-core/src` clean (991 files);
  suite inventory ok (21 suites, +37 absorbed); ratchet provenance (59 consumers),
  shipped-surface `--require-clean`, reachability (1693 modules / 78 unreachable —
  develop's count), dispositions (29 groups), backlog consistency → all exit 0;
  maistro-core wheel builds and imports bare from a clean venv (76 checks).
- Both #2884 gates went red on the merge (`reachability-baseline.json: derivation inputs
  changed since the capture (scripts/check-reachability.py)`) because the branch's
  classified `check-reachability.py` now sits beside develop's re-captured baseline.
  Repaired by the gate's own prescribed path, `capture-baseline-provenance.py --mode
  capture`: exactly one field rewritten (`inputs_sha256` of the reachability row; the
  artifact's `sha256` is unchanged — the walk already matches). Both gates exit 0 after.
- Vulture, CI-exact: exit 1, **1256 → 1301, +45** (24 pydantic, 6 dataclass, **13**
  core-public-api-surface — `record_dispute_lost` is now read in src — 2 protocol port).
  Still unauthorized by the trusted base: `origin/develop:quality/ratchet-authorizations.json`
  has zero marketplace rows; `ratchet_provenance.load_authorizations` reads grants from
  the merge-base by design, so no branch-side edit can pass it. AC1–AC4 remain
  library-seam-verified only (dependencies #2888/#2890/#2891 still open at dispatch).
