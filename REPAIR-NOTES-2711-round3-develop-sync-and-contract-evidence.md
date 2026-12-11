# Issue #2711 — round 3 (CI repair): develop sync + real contract evidence

Branch `auto-2711-2711-decide-commercial-ownership-between-maistro`.
Incoming head `de2ba5ab9bcacfdc1f535afa3a954fb1a3599197`, develop base
`82810ee544714f723aafcc5f7f49704e8867a49b`. Named blockers: **exact-debt-ledger**,
**Quality / Contract markers**, and **Quality gate (Pillars 1–4, 7, 8)** (the last one only
reported "dependency did not succeed", i.e. it was the contract-markers job).

## What the worktree actually contained (salvage first)

Round 2's commits were intact. On top of them sat **uncommitted wreckage from the job that died on
the provider 403** (Flint retired), and it — not the branch — was what the driver's deterministic
checks failed on:

- `packages/maistro-core/src/maistro/runs/__init__.py` had been rewritten down to 1139 bytes: 136
  lines deleted, the re-export `from maistro.runs.*` blocks and the whole `__all__` gone, file
  ending in a stray `+)` with no newline.
- `packages/maistro-core/src/maestro/` existed as an untracked one-file package holding a
  157-byte fragment (`ActiveAttemptExists,\n    AdmissionBinding, …`) — syntactically invalid,
  unrelated to this issue, and not a rename anyone chose.

That is a half-finished write, not a design. It was **preserved, not discarded**:

- full working-tree diff → `/home/dev/maistro/jobs/72ad74c800cb45d399421f49dcb4c620/incoming-2711-worktree.patch`
- both file contents copied to `…/salvage/` (`maestro/runs__init__.py.fragment`,
  `maistro.runs__init__.py.truncated`)
- the unknown `packages/maistro-core/src/maestro/` directory moved out of the repository to
  `…/salvage/moved-unknown-package-maestro/` (moved, not deleted)
- `maistro/runs/__init__.py` was rewritten from `git show HEAD:…` — read-only git, content restored
  to the committed state.

Evidence the restoration was correct, not cosmetic: the driver's `ruff check .` log was 41 F401
"imported but unused" errors plus one `invalid-syntax`, all in those two paths;
`pytest packages/maistro-core/tests --collect-only` reported **202 collection errors**, e.g.
`ImportError: cannot import name 'AdmissionAssessment' from 'maistro.runs'`
(`packages/maistro-core/src/maistro/tasks/idempotency.py:111`). After restoration:
`ruff check .` → `All checks passed!`, and collection is clean (see battery below).

## Develop sync

`git merge origin/develop` (5 commits past the branch's merge base `b6fde2b834`: PRs #2686, #2692,
#2727-adjacent docs, #2735 adoption/trial offer, #2736 referral qualification, plus the D2 record
#2731). **One conflict**: `docs/adr/ADR-INDEX.md`, where both sides appended a row after
`ADR-120326-b51e`. Resolved by keeping both rows in id order (`ADR-120826-2711` then
`ADR-120826-5aba`) — the union, which is what the index generator produces:
`python scripts/check-adr-index.py` → `OK: every ADR-INDEX row agrees with its ADR's front matter`.
Merge commit `1c6d4bd4ba`.

Develop then moved again mid-round (`1e8e74cefd`, issue #2717 / PR #2732 — durable referral
attribution). It was fetched and merged a second time (`96644b48a6`), **no conflicts** — verified
mergeable first with `git merge-tree --write-tree --name-only HEAD origin/develop`, which printed
only the resulting tree. All gate numbers below are measured at that second merge.

## Root cause of the two real gate failures (reproduced locally, then fixed)

`RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py` failed at the
contract-marker ratchet, and `check-contract-markers.py` names why:

```
2 NEW contract claim(s) with no evidence
  declared-kind-unproven::docs/adr/ADR-120826-2711-…md [boundary]
  declared-kind-unproven::docs/adr/ADR-120826-2711-…md [cross-service]
ratchet: contract-markers … 358 reviewed gap(s) -> 360 current gap(s)
```

ADR-032's cross-check, as enforced by that ledger, requires **every kind in a document's
`contracts:` front matter to be marked on a runnable test in that document's `tests:` list**. Round 2
declared `[boundary, cross-service]` and added a fitness suite with **no contract markers at all**, so
both kinds were unevidenced new debt. The `exact-debt-ledger` job runs
`check-ratchet-provenance.py` as its first step, so this single cause failed that job *and*
`Quality / Contract markers`, and `Quality gate (Pillars 1–4, 7, 8)` reported only the dependency
failure. No other ratchet moved (adr-status-language, citation-status, promotion-surface,
reachability, reachability-dispositions, shell-execution, enumerations, lifecycle all reported OK at
the merged tree).

The fix is evidence, not a ledger edit — nothing under `quality/` was touched:

1. `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py` — each of the four
   cases now carries `@pytest.mark.contract("boundary")` + `@pytest.mark.scope("unit")`, the same
   shape as `test_import_boundaries.py:352` and `test_quota_single_authority.py:55`.
2. `docs/adr/ADR-120826-2711-…md` front matter now declares `contracts: [boundary, behavioral]`.
   `behavioral` is genuinely evidenced by the `tests:` list's other entry
   (`test_coin_ledger_conformance.py:48`, module `pytestmark` = `contract("behavioral")`), which is
   the charge-identity behavior Decision 6 rests on.
3. **`cross-service` was dropped rather than marked**, with the reason written into the record
   ("Contract kinds declared, and why `cross-service` is not one of them"): ADR-032 §3 defines the
   kind as a consumer-driven inter-service contract (A2A / published MCP, provider CI against
   consumer contracts). Nothing in this repository exercises the engine↔Stronghold edge — only two
   files anywhere carry the marker (`tests/cross_product_parity/test_cross_product_parity.py:60`,
   `packages/hive-conductor/backend/tests/test_audit_convergence.py:43`), and neither is this seam.
   Marking it here to make a gate green would be the inert decoration ADR-031/ADR-032 exist to
   refuse. #2723's cross-repo conformance suite is where that kind earns its place, and the record
   says so.

## Record re-checked against merged production behavior (not inherited)

The merge put two M7 modules in the engine that a careless reading of the ownership matrix would
call contradictions, so the record now answers them from the tree
("M7 work already merged, read against this record"; the #2718 matrix row was refined accordingly):

| Claim written into the ADR | Probe run on the merged tree | Result |
| --- | --- | --- |
| `referral/qualification.py` is an evaluator, not an authority | `sed -n '1,70p'` + `grep -cE "balance\|credit\|invoice\|coin"` | docstring at `:10` "This module is an evaluator, not an authority", `:13` "owns no store, schedules no work, mints no identity"; **0** money-word hits |
| no concrete money ledger anywhere, new packages included | `test_engine_ships_no_concrete_money_ledger` scans every `packages/*/src` + `packages/hive-conductor/backend` | passes; `grep -rn "charge_usage\|CoinLedger" …/referral …/adoption` → no hits |
| `adoption` carries no trial economics | `grep -n "credits or limits" …/adoption/types.py` | `types.py:11` — `TrialOffer` "intentionally carries no duration, credits or limits", deferring to #2715/#2709 |
| the execution/admission spine is still commercial-free after the merge | `pytest packages/maistro-core/tests/fitness -q --timeout=30` | 51 passed (spine roots unchanged by the merge) |
| **`workspaces/referral_attribution` (PR #2732) holds no money state** | `grep -cE "balance\|credit\|invoice\|coin\|charge_usage"` over its seven modules | **0** in every module; `model.py` keeps opaque `customer_id`/`referrer_id`/`referral_token` + policy metadata only |
| **…and reaches no runtime path** | `grep -rn referral` over `maistro/{graph,scheduling,runs,tasks,orchestrator}`; `grep -rln referral_attribution packages/*/src` | no spine hits; only `maistro/container.py` (wiring at `:137`, field `:321`, seam `:339`) and the package itself |
| **…but it settled D4's open item 3 unilaterally** | `model.py:12` | `DEFAULT_REFERRAL_EXPIRY_DAYS = 30` and `FIRST_ELIGIBLE_WINS` — the record now lists #2717's placement as an **open conflict** rather than adopting it |

## Fifth executed case: the new commercial surfaces stay out of the spine

Because PR #2732 landed durable attribution state while the record was under review, the boundary
suite gained a fifth case rather than a new paragraph:
`test_execution_spine_does_not_reach_a_commercial_product_surface` asserts that no module under
`maistro/{graph,scheduling,runs,tasks,orchestrator}` imports
`maistro.workspaces.referral_attribution`, `maistro.referral` or `maistro.adoption`, and that each of
those three packages still exists — so a rename cannot turn the guard into a no-op. It is marked
`contract("boundary")` + `scope("unit")` like the rest.

Non-vacuity was proved by experiment, not argument: a scratch module
`packages/maistro-core/src/maistro/graph/_plant_check_tmp.py` containing
`from maistro.referral.qualification import ReferralQualification` made the case fail with

```
AssertionError: the execution/admission spine reached a commercial product surface, which
ADR-120826-2711 keeps out of every runtime path:
{'graph/_plant_check_tmp.py': ['maistro.referral.qualification']}
1 failed, 4 deselected
```

The scratch file was then removed (`git status` shows only this lane's intended files) and the suite
returned `5 passed`. `docs/testing/inventory-notes/commercial-ownership-boundary-fitness.md` was
raised from `+4` to `+5` in the same commit, and `check-suite-inventory.py` confirms the count.

## Validation battery (all executed in this worktree after the edits)

| Gate | Command | Outcome |
| --- | --- | --- |
| deps | `uv sync --locked --all-extras` | ok |
| lint | `uv run ruff check .` | `All checks passed!` |
| format | `uv run ruff format --check .` | `7802 files already formatted` |
| **exact-debt-ledger step 1** | `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py` | **rc=0**, ten `OK` lines, zero `FAIL`, all nine ratchets OK, contract gaps steady at 358 |
| **exact-debt-ledger step 2** | `uv run python scripts/check-shipped-surface-truth.py` | rc=0, `Shipped-surface truth matrix is complete.` |
| **exact-debt-ledger step 3** | `RATCHET_BASE_REV=origin/develop uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | rc=0, `1201 reviewed identities -> 1201 findings` (base `1e8e74cefdcc`, candidate `96644b48a611`) — **no baseline amendment was needed or made** |
| **contract markers (own job)** | `uv run python scripts/check-contract-markers.py` | rc=0, `OK: every contract claim is either evidenced or recorded with a reason.` |
| Pillar 7 | `PYTHONPATH=packages/maistro-core/src uv run pytest packages/maistro-core/tests/fitness -q --timeout=30` | 52 passed |
| cited suite | `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -q` | 8 passed (behavioral evidence is runnable, not just marked) |
| new tests | `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -q` | 5 passed |
| collection health | `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run pytest packages/maistro-core/tests --collect-only -q` | `20078 tests collected`, **0 errors** (was 202 errors in the dirty tree) |
| suite inventory | `uv run python scripts/check-suite-inventory.py` (21 suites) and `--suite packages/maistro-core/tests` | `ok: 21 suite(s) match the recorded inventory`; `ok: 1 suite(s) match the recorded inventory` with the note raised to +5 |
| index | `uv run python scripts/check-adr-index.py` | OK |
| status language | `uv run python scripts/check-adr-status-language.py` | `ok: 0 … no new ones, none stale` |
| citations | `uv run python scripts/check-citation-status.py` | OK, 0 exceptions |
| backlog | `uv run python scripts/check-backlog-consistency.py` | OK, 167 items |
| doc links | `uv run python scripts/check-doc-links.py` | 3914 files, 0 broken relative links |
| registry lint | `uv run python -m maistro_registry.cli lint . --strict` | 456 files, **0 errors, 0 warnings**, 0 dangling/cited-test-path findings, 199 test-evidence debts (unchanged) |

No ledger or grant file was modified (`git status` after the battery shows only this lane's docs,
this lane's test file, and the merge).

## The one gate that still reports red here, and why it is not this lane's

`uv run python scripts/check-ac-state.py --run-tests --ratchet` reports
`design_coverage: 41.5529 falls below the floor of 46.1598`. Round 2 proved the mechanism
("The one red gate is pre-existing, not this lane's") and this round confirms it again on the first
merged tree (measured at `1c6d4bd4ba` against base `82810ee54471`; the second merge is this lane's
docs plus its own fitness file, which cannot enter the metric):

- The metric is computed only over `Accepted | Fully Specced | Implemented` ADRs. Neither
  `ADR-120826-2711` (Proposed, this lane) nor `ADR-120826-5aba` (Proposed, from develop) appears in
  the report's `per_decision` list — verified programmatically from the freshly written
  `quality/ac-state.json`: `170` decisions, `2711 present? []`, `5aba present? []`.
- The merged tree measures **exactly the same 41.5529** round 2 measured at base `157f1360dd`, with
  every non-test-sensitive counter identical (`87` zero-scoring decisions, `67` no-criteria,
  `76` specs-implementing-no-ADR, `31` taken-ADRs-with-no-spec, `7`, `2`). Only the service-dependent
  `reachable` aggregate can differ locally: the sandbox has no Postgres/Redis/MinIO/LiteLLM, so AC
  tests that need them never reach the rung the banked note measured in CI.
- Fixing it locally would mean banking/raising a floor in `quality/ac-state-notes/`, which this role
  may not do. In CI the gate passed at `de2ba5ab9b` with services up (board accounting lists only the
  three jobs above), and nothing this round changed touches AC ids, `@pytest.mark.ac` tests or ADR
  status.

## Residual risks

1. **Owner ratification is still required and is not this lane's act.** #2711's first criterion is
   "Ratify ownership/ADR"; the record stays `Proposed` with the procedure written out, per epic #2704
   ("Decisions must be ratified before affected implementation, not guessed by the Fleet").
2. `design_coverage` in CI is a develop-wide measurement, not this lane's. If it goes red after this
   merge, read the log: the same figure reproduces at base in a service-less sandbox.
3. The record now explicitly tolerates an **engine-side deterministic evaluator** over provider
   billing evidence (#2718) while keeping the authority and the durable record in Stronghold. If the
   owner reads Decision 1 more strictly — no engine-side qualification logic at all — the #2718 row
   and the new subsection are the two places to amend, and merged PR #2736 would need relocating.
4. `cross-service` remains undeclared by design; adding it later requires a marked, runnable
   cross-repo conformance test (#2723), not a front-matter edit.
5. **The #2717 row is a recorded conflict, not a settled placement.** develop now ships a durable
   engine-side attribution store with its own migration (`workspaces/referral_attribution`,
   `alembic/versions/076_referral_attribution.py`, wired at `container.py:321`), and it pins D4's open
   item 3 (30-day expiry, `first-eligible-wins`) without citing an ownership record. This lane wrote
   the conflict into the record and executed the runtime-leakage half of it; resolving the placement
   half is the owner's ratification decision (adopt engine-resident evidence and amend Decision 1, or
   relocate the store to Stronghold). Nothing here pretends the record already decided it.
6. Seven choices inside D4 stay open (transport of the commercial event boundary, the billing-period
   definition, attribution tie-break/expiry, reconciliation cadence/owner, attribution-key retention,
   #2726's read path, and #2711's native GitHub hierarchy). The last one this lane cannot touch: no
   GitHub mutations.
7. Develop moved twice while this round ran (`82810ee544` → `1e8e74cefd`). The branch now contains
   `origin/develop` as an ancestor; a further tip advance is resolved by the merge queue, and both
   merges here were conflict-free apart from the single `ADR-INDEX.md` row union.
8. The worktree is left clean at the round-3 commit; the salvaged wreckage lives in the job
   directory, not in the repository.
