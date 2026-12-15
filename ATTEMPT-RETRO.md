# ATTEMPT-RETRO — L2893, issue #2893 (conductor transaction fee), CI-repair round at `39461e7b47`

## What I tried
- Diagnosed the exact-debt-ledger root cause prior rounds mislabeled: the 7
  conductor-fee identities WERE banked (merge commit `05ed14a940`) but in
  vulture's render format `path:line: message`, not the ledger's
  line-number-independent stable key `path::message`
  (`check-vulture-baseline.py` `Finding.stable_key`) — so the gate counted
  each identity as simultaneously NEW and "no longer found"; rows were also
  appended out of the ledger's sorted position.
- Used the CI-repair exception as instructed: rewrote the candidate ledger
  with the gate's own `--update` at CI's exact scan argv (`packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`). Verified the diff is a
  pure normalization — same 7 identities, reformat + sort, set-difference
  checked against a pre-edit backup; committed as `39461e7b47`.
- Ran the exact-debt-ledger job locally with CI's exact argv:
  `check-ratchet-provenance.py` exit 0 (all 9 ratchets OK — adr-status,
  citation, promotion-surface 467 modules, reachability 75/1629,
  dispositions 75/75, shell-execution 3/3, contract-markers 358/358,
  enumerations, lifecycle — plus 60 provenanced JSON consumers);
  `check-shipped-surface-truth.py --require-clean` exit 0.
- Re-proved the issue contract first-party instead of trusting prior claims:
  read `packages/maistro-core/src/maistro/protocols/conductor_fee.py` (388
  lines, 13 named rules, engine-owned `LEG_TIERS` tier table), the seam
  exported from `maistro.protocols`; ran both suites → 61 passed.
  Conformance is non-vacuous: reference adapter + 12 broken adapters, each
  proven to fail the rule it names (`test_conductor_fee_conformance.py:659`);
  degenerate paths asserted (refusal records nothing and moves nothing,
  replay returns the original receipt and records nothing new, `fee_key=None`
  records unconditionally, explicit `fee_basis_sats=0` prices the zero basis,
  no settle nets a negative receiver).
- Driver battery re-confirmed: ruff check / format clean; suite inventory ok
  (core 21156 = recorded baseline, +61 delta already in the lane note
  `docs/testing/inventory-notes/conductor-transaction-fee-2893-c8580af3.md`).

## What worked
- `--update` normalization: post-fix gate output has no "Candidate ledger
  bookkeeping still needs attention" section — candidate_added and
  candidate_removed both cleared; `unclassified: 0`, `never_allowlist: 0`.
- All non-vulture ratchets and provenance/shipped-surface steps pass with
  CI's argv at `39461e7b47`; the develop sync (05ed14a940) introduced no
  regressions.
- 61/61 fee tests green first-party; inventory matches recorded baseline.

## What didn't
- The vulture gate still exits 1 on trusted-base authorization: "New Vulture
  debt is not authorized by the trusted base. Running --update in this branch
  cannot authorize it; land a reviewed grant first."
  `quality/ratchet-authorizations.json` at merge base `330ca84812` carries 104
  vulture grants, none for conductor_fee. `load_authorizations` reads the BASE
  revision by design (two-merge rule), so no in-branch edit can authorize, the
  lane exception covers only `vulture-baseline.json`, and GitHub mutations are
  prohibited — the grant merge is structurally outside this lane.

## What might work next
- Land the reviewed grant on develop FIRST (two-merge round). Exact keys
  (verified against existing entry format): under `"vulture"`,
  `packages/maistro-core/src/maistro/protocols/conductor_fee.py::unused
  method 'fee_for_leg'` / `method 'fee_schedule'` / `method 'settle_transfer'`
  / `variable 'from_principal_id'` / `variable 'to_principal_id'` /
  `variable 'fee_key'` / `variable 'pass_through_reason'`, each with owner,
  issue (#2893), and a reason naming the deliberate-unwired-seam posture
  (ADR-120826-2711, ConductorFeeLedger precedent: strike_recovery, interop).
  Then merge develop into this branch (or land it after) — the gate goes green
  with no further code change; candidate banking is already correct here.
- Everything except that grant round is validated green at `39461e7b47`;
  when #2891's exchange seam lands, source its quote fee leg from
  `ConductorFeeSchedule` (out tier) so the two seams share one rate source.
