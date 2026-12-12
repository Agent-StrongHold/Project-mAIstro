# Attempt retro — lane L2828, repair of #2828 (PR #2835) at 6cbb5ae55a

## What I tried
- Resolved the in-progress develop-sync merge of origin/develop (b51b303cfa): only conflict was ATTEMPT-RETRO.md (both sides committed; kept lane side, incoming side recoverable at b51b303cfa). Commit b343bc6cc7.
- Ran the failing CI job `exact-debt-ledger` end-to-end with CI's exact steps: `check-ratchet-provenance.py`, `check-shipped-surface-truth.py`, `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — all exit 0 (vulture 1196/1196 reviewed, unclassified 0). No ledger amendment needed: the old failure was at 0841142dc3; 6cbb5ae55a's CLI wiring already cleared it.
- Reproduced the other prior CI failure, diff coverage, per CI mechanics: `coverage run --branch --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests/fleet_comms/`, `coverage xml`, `check-diff-coverage.py /tmp/2828-coverage.xml --base origin/develop` — exit 0, all 4 changed src files ≥90% lines / ≥80% arcs.
- Closed the flagged criterion-2 evidence gap with one focused test: `test_rejected_ask_reflects_the_reason_on_the_shared_inbox` — a rejection decided from a different surface reflects outcome+reason verbatim on the one shared inbox, and `corrective_result` says the same thing. Proved it fails against the regression it names (mutation: drop reason from ledger detail → exactly this test fails; reverted via edit).
- Updated `docs/testing/inventory-notes/2828-decision-stream.md` (+12) and the test file's criteria map.
- Battery: ruff check + format clean, fleet_comms 80 passed, suite inventory ok (20852), mypy fleet_comms clean, full maistro-core 19434 passed / 1409 skipped / 9 xfailed (15:42).

## What worked
- The vulture failure was already fixed by the prior commit's wiring-first approach — running the gate with CI's exact args before touching anything avoided a guessed ledger amendment (which would have been rejected anyway: grants read from merge base).
- The mutation check caught a real contract subtlety: the ledger keys rows by (lane, kind, subject), so a cross-surface decision lands under the decider's lane — two rows on the same one ledger, both visible. First test draft wrongly expected collapse into one row.

## What didn't
- Wiring `corrective_result` into the graph execution loop (HITL answer path / fence nodes) was deliberately NOT done: the registry is in-memory while durable-run settlement is multi-process and a strict single authority (ApprovalStore.resolve → submit_hitl_answer); wiring an in-memory process-global there would be a cross-process correctness bug and a second decision authority. hive-conductor consumes no fleet_comms (grep: zero imports), so no in-repo consumer exists yet.

## What might work next
- Store-backed DecisionStreamRegistry following the ApprovalStore pattern (durable rows, replayable) BEFORE any graph-loop wiring; then a fence/HITL consumer can record decisions during HITL pauses.
- Criterion 5 (keyboard/screen-reader on a worksurface) remains unverifiable in-repo: no worksurface UI exists in this repository (downstream Stronghold surface).
- Durability of the in-memory registry is the main residual risk for product adoption; two-surface evidence stays at registry/FleetComms/CLI level, not an end-to-end LLM turn.

## Residual risks
- mypy --strict over all of maistro-core has 1 pre-existing error (`cli/_install.py` bootstrap import; missing optional extra) — not mine, unchanged.
- The full-tree pytest has ~34 pre-existing collection errors without services up; scoped to maistro-core here.
