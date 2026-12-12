# Attempt retro — lane L2828, verification/repair of #2828 (PR #2835) at c4db621987

## What I tried
- Re-ran the failing CI job `exact-debt-ledger` end-to-end with CI's exact steps at c4db6219870a: `check-ratchet-provenance.py` (exit 0, all 10 ratchets OK vs base b51b303cfa), `check-shipped-surface-truth.py` (exit 0), `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (exit 0; 1196/1196 reviewed, unclassified 0). No ledger amendment needed — the recorded failure is at 0841142dc3, and 6cbb5ae55a's CLI wiring already cleared it; amending quality/vulture-baseline.json without a failing gate would have been an unauthorized grant (merge base has no entries for this module).
- Reproduced the diff-coverage gate per CI mechanics: `coverage run --branch --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests/fleet_comms/` (80 passed), `coverage xml`, `check-diff-coverage.py /tmp/2828-coverage.xml --base origin/develop` — exit 0, all 4 changed src files ≥90% lines / ≥80% arcs, 3 test files exempt by declaration.
- Verified every AC against reachable production behavior + meaningful tests: read `decision_stream.py`, `layer.py`, `cli.py`, `__init__.py` and all criteria tests; ran `pytest packages/maistro-core/tests/fleet_comms/` (80 passed), `check-suite-inventory.py` (ok, 21 suites), `ruff check .` + `ruff format --check .` (clean), `mypy packages/maistro-core/src/maistro/fleet_comms` (0 issues).
- Proved the AC-2 tests are meaningful by mutation: dropped `{reason}` from the `corrective_result` composition in `layer.py` → `test_rejection_reason_composes_the_corrective_tool_result` and `test_rejected_ask_reflects_the_reason_on_the_shared_inbox` both FAILED (catch the regression they name); reverted via edit; `git status` clean afterwards; 9/9 decision-stream tests pass on the reverted tree.
- Confirmed with greps: "worksurface" appears only in `fleet_comms/decision_stream.py` + its tests (no worksurface UI in-repo; hive-conductor's frontend is a different product); `corrective_result|decision_stream|DecisionStreamRegistry` have zero consumers outside `fleet_comms/` and its tests.

## What worked
- Running CI's gates with CI's exact arguments before touching anything: exact-debt-ledger and diff-coverage both pass at this head, so no repair edit was needed (a guessed ledger amendment would have been rejected: grants read from the merge base).
- The mutation check re-proved AC-2's test meaningfulness independently of the prior attempt's claim.
- AC evidence: AC-1 (two surfaces/one outcome, `already_decided` echo, global-stream variant), AC-3 (revision change invalidates, stamps stale record, `approval_invalidated` audit), AC-4 (every decision + invalidation audited; repeat adds no event), AC-6 (decisions land on the same `AttentionLedger` — one inbox, #1049) all have executable tests that pass.

## What didn't
- AC-2's full intent is still boundary-level: `FleetComms.corrective_result()` + the `corrective_result` CLI op produce the model-visible correction and tests prove the reason verbatim, but no graph-loop consumer exists (HITL answer path / fence nodes never fetch it). Wiring the in-memory registry there would be a cross-process correctness bug and a second decision authority beside `ApprovalStore.resolve` — deliberately not done, consistently across three attempts.
- AC-5 (keyboard/screen-reader on a worksurface) remains unverifiable in-repo: no worksurface UI exists in this repository.

## What might work next
- Store-backed `DecisionStreamRegistry` following the `ApprovalStore` protocol pattern (`capabilities/approval_store.py:279`: durable rows, verified-actor `resolve`, replayable) as its own step BEFORE any graph-loop wiring; then a fence/HITL consumer can fetch the corrective result during HITL pauses without creating a second authority.
- AC-5 needs owner/downstream (Stronghold worksurface) evidence; nothing in-repo can prove it.

## Residual risks
- In-memory registry: decisions are process-local, not durable/replayable — the main product-adoption risk and the blocker for graph-loop wiring.
- Full-tree pytest has ~34 pre-existing collection errors without services up; verification scoped to maistro-core/fleet_comms.
