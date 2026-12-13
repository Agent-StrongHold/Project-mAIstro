# Attempt retro — lane L2828, independent verification round at head d9f8fc5cb4 (PR #2835)

## What I tried
- Read the full issue (#2828), dispatch context, driver check logs (check-0..4: uv sync, ruff, fleet_comms 45-subset, inventory — all pass), and the inherited NEEDS-DEEP-REVIEW block from job 4be90db99e.
- Re-proved every named merge-queue failure at this exact head with CI's exact argv: `check-durable-table-inventory.py` -> "ok: 136 durable tables" + `tests/test_check_durable_table_inventory.py` 37 passed (the `test` job failure); `check-frontend-typed-client.py` exit 0 "none new" + mypy 10-package argv "Success: no issues found in 1215 source files" (lint-and-type-check); bandit security.yml argv Medium+ 0 (SAST); suite inventory 21/21 ok / 41207 unique; ruff check + format --check clean; provenance/shipped-surface/vulture 1196/1196 all exit 0, no ledger amendment.
- Ran the fleet_comms suite (90 passed), inspected the AC-mapped tests for meaning (cross-root store echo, two real CLI subprocesses, restart replay, invalidation stamping, audit).
- Ran independent cross-process acceptance probes (`python -m maistro.fleet_comms --decision-store`): second process's contradicting decision returns already-decided with the first outcome; corrective_result carries the reason verbatim + retry-differently; a rev-4 decision stamps the rev-3 approval invalid and the rev-3 corrective says it no longer applies; audit replays with a stable decision id. Without the store, two processes still contradict (memory default process-local by design).
- Verified inventory notes (2828-decision-stream.md +14, 2828-decision-stream-durability.md +8) are honest with verification-limits sections; no test changes this round so no new note.
- Confirmed the architecture facts: zero FleetComms references in packages/hive-conductor (grep exit 1); production permission path is the HITL answer route settling the Container-selected ApprovalStore (routes/hitl.py:240); #1049 services/attention.py projects hitl/failed-run/message/optimizer/pack-promotion/discovery sources only.
- Recorded round-4 evidence in REPAIR-2828-NOTES.md; no code edits.

## What worked
- Every named CI failure from the last merge-queue evaluation is fixed at this head and reproducibly green: the durable-table retention entries (136), the bandit-clean SELECT literals, and the develop-merge cure for the typed-client ratchet.
- The "Event loop is closed" errors in the CI test log are documented pre-existing teardown noise, not failures (.github/workflows/quality.yml:114-116) — the only real assertion failure was the durable-table test, now passing.
- The AC-1..AC-4 tests are meaningful, and the durable store behaves as claimed at real process boundaries, confirmed by probes independent of the test suite.

## What didn't
- AC-5 and AC-6 remain unproven product work: no worksurface composes the stream (owner walkthrough is a human artifact the issue demands), and hive-conductor has zero FleetComms references — routes/attention.py still projects services.attention and no route reads the durable decision store. Three consecutive retros agree; not closable by CI repair from this lane.

## What might work next
- AC-6: project the decision stream into the #1049 Workspace attention — extend services/attention.py's projection (a decision-stream source_kind backed by the same durable rows) and/or extend the ApprovalStore/HITL authority with revision/reason metadata per the prior retro's sanctioned direction; never fork the authority. Prove two product surfaces (chat HITL route + one worksurface route) deciding one row.
- AC-5: add the worksurface with keyboard/screen-reader deciding paths (existing hive frontend a11y suite patterns), then obtain the owner walkthrough the issue requires.
- Re-run hosted CI on PR #2835 at this lineage: the previously failed checks (test, lint-and-type-check, coverage, SAST) should pass; docker-build/e2e integration-scope jobs remain locally unproven.

## Historical appendix
Rounds 1-3 (durable stream + corrective delivery; develop syncs; CI-gate repair) are recorded in REPAIR-2828-NOTES.md and the prior retro preserved in git history (d9f8fc5cb4: ATTEMPT-RETRO.md), including the memory-store counterexample reproduction and the CI argv evidence at 5d6d09c33e/634cb6fd52.
