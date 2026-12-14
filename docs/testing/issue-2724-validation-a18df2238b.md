# Issue #2724 — the `race` vector is provable today, and the door delegates atomicity

**Verdict: still not certifiable; this round closes one acceptance gap and adds one
executable upstream requirement. Not integration approval.** Tested tree:
`a18df2238bf6639b82426315f1b96c6e17b8851e` plus this round's test-only increment (the
commit that carries this file). Job: `33fa8348abe34c849c6fb19296f8da6f`. Commands and
logs: that job's `validation/` directory (`01`–`11`, plus `COMMANDS.md`). No driver
`check-*.log` was supplied at entry; every number below was executed fresh by this
writer against this tree.

## Why this round is not another BLOCKED re-record

Six prior cycles produced no artifact at all: the supplied previous result
(`bc593f34a2c549f9aa2e76ed56ed7f7a`) died at **1.04s** with
`failure_kind: provider_error`, `checks: []`, model
`nous/meituan/longcat-2.5-preview:free` "no longer available", and the cycle history
lists six consecutive no-artifact cycles. Each earlier *completed* round re-measured the
same two production blockers and committed a documentation record. Re-measuring a
verdict is not progress, so this round instead did what the prompt asks: checked every
acceptance criterion against **reachable production behavior** rather than against the
lane's own prior claims.

One recorded blocker did not survive that check.

## `race` was over-blocked, and is now executed coverage

`BLOCKED_VECTORS` justified `race` with "a single process cannot exhibit the
interleaving this vector names". It can — concurrent delivery of one credential to the
shipped door is exactly that interleaving, and it is the failure mode the door owns. Two
nodes now drive `maistro_server.main.app` and pass:

| Node | Result |
| --- | --- |
| `TestAC1RaceBoundary::test_concurrent_settles_race_a_one_use_token_to_a_single_winner` | 8 concurrent offers, one-use invite → exactly **1** × 201, **7** × 404 carrying the forgery wording, **1** settlement recorded whose payload is one whole offer, invite `SETTLED`, `uses == 1`, later view 404 |
| `TestAC1RaceBoundary::test_concurrent_settles_race_never_extends_an_invite_past_its_max_uses` | 10 concurrent offers, three-use invite → exactly **3** × 201 with 3 distinct settlement ids, **7** × 404, 3 recorded settlements from 3 distinct offers, then a fourth settle is refused and the audit stays at 3 |

`race` therefore moves to `COVERED_VECTORS["AC1"]`. `test_vector_table_matches_the_harness_vocabulary`
and `test_covered_vector_nodes_survive_the_gate_citation_rule` re-run the real
`_covers_problems` rule against this real file, so the move is only valid while a
passing node that *names* the vector exists — an upstream rename or an added `xfail`
reds the table instead of silently re-blockening it.

## New finding: the single-winner answer is the store's, not the door's

The door's routes do not enforce the use budget across the write:

* `packages/maistro-server/src/maistro_server/api/interactions.py:413-424` — the handler
  calls `gateway.resolve(...)` and only then `gateway.settle(...)`.
* `packages/maistro-core/src/maistro/interactions/gateway.py:190-200` — `settle` re-reads
  the invite, refuses when `uses_remaining() <= 0` (`gateway.py:147`), and only then calls
  `record_use`.
* `packages/maistro-core/src/maistro/interactions/store.py:74-75` — the contract states it
  out loud: *"The gateway is responsible for checking `uses < max_uses` before calling."*

No await in that chain suspends today, because `InMemoryInteractionInviteStore` is a dict
(`store.py:106-172`), so a handler runs to completion once entered. Wrap the *same* store
so each call yields once — the minimum behaviour of any store that talks to a database, a
disk or another process — and the shipped door settles one one-use invite eight times:

```
uv run pytest tests/test_external_interaction_production_vectors_2724.py::TestAC1DurableStoreRaceRequirement --runxfail -q
# 1 failed ... _DurableStoreDoubleSpend: 8 settlements for one one-use invite
```

`TestAC1DurableStoreRaceRequirement` pins that as a **strict** expected failure with
sequential-replay and fresh-gateway controls inside the same node, so it cannot pass by
accident and must XPASS (forcing replacement by a real two-replica run) the day the window
closes. The probe drives the `InteractionInviteStore` seam through a double: it is
explicitly **not** shipped composition and **not** citable evidence — `_covers_problems`
refuses it as an expected failure regardless. It is a requirement handed to A8 (#2721):
a durable invite store must settle a one-use invite once under concurrent delivery, because
these routes will not do it on the store's behalf.

## Executed battery

| Step | Outcome |
| --- | --- |
| `check-external-interaction-certification.py` (report) | exit 0, `ADMISSIBLE landed=9/9 missing=none`, `certified=False` |
| `check-external-interaction-certification.py --gate` | **exit 1** — no claim is made and `exit_ready` is `false` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **310 passed, 4 xfailed** (was 308/3) |
| `...::TestUnverifiedContactBoundary --runxfail` | **2 failed** — copied-recipient GET 200 / settle 201, forged control 404 |
| `...::TestInviteReconstructionBoundary --runxfail` | **1 failed** — outstanding invite 404 after fresh invite 200 |
| `...::TestAC1DurableStoreRaceRequirement --runxfail` | **1 failed** — 8 settlements for one one-use invite |
| `MAISTRO_TEST_PG_DSN=… MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q` | **12 passed, 0 skipped**; alembic head **076**; container `maistro-test-2721-pg` (`pgvector/pgvector:pg18`, 127.0.0.1:5434) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1074 passed, 76 skipped, 4 xfailed** (AC3 internal regression incl. gateway 2719) |
| `ruff check .` / `ruff format --check .` | pass / 7955 files already formatted |
| `check-suite-inventory.py` (+ `--suite tests/`) | ok, 21 suites; delta recorded as `tests/: +3` |
| `check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`, `check-test-duplicates.py`, `check-contract-markers.py` | all pass |
| `git diff --numstat 47fe63e7… -- quality/` | empty — vulture/radon/grant ledgers untouched |

## Acceptance criteria, restated against evidence

* **AC1 — BLOCKED (narrower).** Covered by executed nodes now: `no_account_required`,
  `replay`, `race` (new), `revoked_link`, `forwarded_link`, expired link. Still blocked:
  `independent_branch_progress` and `restart`, both on #2721's durable store and canonical
  continuation through this door; the impersonation pair reproduces on #2706.
* **AC2 — BLOCKED.** Passing: `cross_tenant`, `payload_change`, `wrong_identity` (as a
  non-oracle), `scanner_get`, `malicious_input`, CSRF refusal. Blocked: `weak_factor`
  (#2706 + #2712) and end-to-end `cancellation` (#2721); the typed-contract refusal after
  cancellation/timeout is proven on real PG at the canonical seam, not through HTTP.
* **AC3 — locally green**, not claimed: 1074 passed for the internal HITL/durable-run set
  at this tree; a claim additionally needs AC4.
* **AC4 — UNVERIFIED for hosted evidence.** The gate step is wired in
  `.github/workflows/quality.yml`; hosted CI results and UAT against a deployed
  Entra/Google test bed cannot be produced from this lane (no GitHub mutation permitted,
  no deployed environment reachable).
* **DOD — refused.** Composition is ADMISSIBLE 9/9, but `#2706`'s verified principal is
  still unwired to the door and `#2721`'s durable store does not back it. Implementing
  either here would create the parallel authority the definition of done forbids.

## Re-admission conditions for `exit_ready: true`

1. #2706 verified identity reachable from `external_view`/`external_settle` so the
   impersonation xfails go green (then delete the `xfail`, do not leave it strict-XPASSing).
2. #2721 durable `InteractionInviteStore` wired at `main.py` startup, **plus** the store
   settling a one-use invite once under concurrent delivery — the requirement this round
   pins; then replace `TestAC1DurableStoreRaceRequirement` with a two-replica run.
3. A real restart and independent-branch proof through the door on PostgreSQL.
4. Candidate SHA published with hosted CI (`quality-convergence` step) and UAT evidence.

If any of those lands and the table is not updated in the same change,
`test_vector_table_matches_the_harness_vocabulary` and the blocked-vector mirror
assertion are the checks that notice.
