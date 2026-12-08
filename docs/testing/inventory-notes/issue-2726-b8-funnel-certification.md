---
inventory-delta:
  packages/maistro-core/tests: +21
  packages/maistro-server/tests: +2
---
# issue-2726-b8-funnel-certification

Issue #2726 ([M7][B8] "Certify adoption funnel and paid-retention referral
economics"), round 8, after merging develop base
`e074944abdf61d1b35f9e06e6a7af175a481f63f` (B3 #2735, B6 #2736, D2 #2731)
into the certification branch.

## What moved

Two new test modules; no test removed or renamed.

- `packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py`
  (+21 node IDs) — the certification itself, executed against the merged
  production path for the first time. It composes the trial-offer flow
  (`maistro.adoption`, B3) with the full-month qualification evaluator
  (`maistro.referral`, B6) along one fixed funnel timeline and asserts,
  AC by AC: no reward eligibility at any stage before the exclusive month
  boundary and eligibility exactly at it (AC1, 4 negatives + 1 positive);
  replayed and reordered deliveries — including other-timezone renderings,
  all 120 permutations — yield one identical record (AC2); refund and
  chargeback before vesting void the reward and after vesting revoke the
  completed month while keeping its evidence (AC3, 4 cases); the merged
  records carry no identity field, so neither can become a self-referral
  authority (AC3, structural); a resolved `off` promotion mode emits no
  promotion fact, refuses acceptance, provisions nothing and still records
  the explicit decline (AC4); the engine prices nothing and reads only the
  provider's settled amount, with the D2 discount rules (AC5, 4 cases); and
  the graph runtime's transitive import closure, run in a fresh
  interpreter, loads no commercial module (AC5).
  - 19 pass. 2 are `xfail(strict=True)` because the criteria they name
    **fail against the merged path today**; both were reproduced with
    `--runxfail` before being marked:
    - AC2 concurrent acceptance: `TrialOfferService.decide` reads the store
      (`maistro/adoption/service.py:361`), provisions (`:482`) and only then
      saves (`:389`) with no claim in between, so 8 concurrent accepts of
      one settlement call the provisioner 8 times and emit 8
      `trial_accepted` events although the record converges on one identity.
    - AC3 mid-cycle cancellation: ADR-120826-5aba lines 171-173 say a
      mid-month cancellation without refund "still counts ... The
      qualification stands"; the merged evaluator refuses with
      `terminated_before_month_completed`
      (`maistro/referral/qualification.py:580`), pinned by
      `tests/referral/test_qualification.py:168`.
- `packages/maistro-server/tests/api/test_adoption_b8_certification.py`
  (+2) — the production HTTP path: register -> receipt -> offer -> accept
  through the real router, then the evaluator's verdict across the funnel
  (AC1), and a tenant-resolved `off` mode over HTTP (AC4: 204 with an empty
  body, 403 on acceptance, decline recorded, receipt unchanged).

`packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
was corrected in place (still 2 node IDs): its decision-record scan now keys
on `Issue: #NNNN` link lines — the way ADR-120826-5aba claims #2709 —
instead of subject phrases, and its migration scan on `referral` instead of
`referral`/`attribution`. After D2 merged, the phrase scan reported D1 and
D4 as ratified because D2's *Out of scope* section mentions them, and
reported a referral migration because of an unrelated comment in
`alembic/versions/068_legacy_principal_ownership.py`. The gate now lists
exactly the eight real gaps (B4 #2716, B5 #2717, B7 #2723 and its
migration, the B2 #2715 migration, D1/D3/D4).

## Evidence

- `uv run pytest packages/maistro-core/tests/fitness -q` — **75 passed,
  3 xfailed** (57 node IDs before this round: 56 passed + 1 xfailed).
- `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py
  packages/maistro-server/tests/api/test_adoption_api.py -q` — 18 passed.
- The two xfails fail for the stated reasons under `--runxfail`
  (`assert 8 == 1`; `('terminated_before_month_completed',)`).
- `uv run ruff check .` and `uv run ruff format --check .` — clean.
- `uv run python scripts/check-suite-inventory.py` — matches with this
  note's `+21` / `+2`.
