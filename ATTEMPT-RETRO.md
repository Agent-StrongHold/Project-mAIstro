# ATTEMPT-RETRO — L2885 stacked dependent-Run decisions (verify/repair round @ 1881b9e7b9)

## What I tried
- Snapshot: issue #2885 only; head `1881b9e7b9`, base `330ca84812` (develop merge already resolved in `6f05de8bcd`). No tree edits this round — verification + evidence.
- Read the verifier's `check-*.log` (job `78a84303`): uv sync, ruff check, ruff format, targeted `test_stacked_run_decisions.py` (16 passed), suite-inventory — all green; then independently re-ran everything, trusting no prior claim.
- Read production paths end-to-end: `services/stacked_run_decisions.py` (select/validate/decide/cascade/outbox reconcile), `routes/attention.py` (403/404/409/400/503 mapping), `services/attention.py` (one-item collapse), `chat_completion.py` correction section, `Attention.tsx` disabled controls, `decision_store.py` thread-safety.
- Ran CI's exact `test`-job steps locally: server (889), turing (264+146), design (782), ext-harness (273), ext-sdk (147), root suite (7284 passed, 0 event-loop errors), OpenAPI types diff (no diff).
- Replicated coverage producers for both touched roots and ran the diff gate with CI argv: `check-diff-coverage.py --base 330ca84812` → ok (5 changed files measured, 1 exempt).
- Ran ledger/provenance gates with CI argv: vulture-baseline (1195=1195, 0 unclassified), ratchet-provenance, shipped-surface-truth --require-clean, stale-baselines (3 artifacts), capture-provenance --mode verify, suite-inventory, doc-links, backlog-consistency.
- Diagnosed the one local full-suite failure: `test_evolution_cadence_charter.py::test_valid_charter_...` breaches the coverage-producer's `--timeout=30` on this slower machine (passes alone in 50s; untouched by this branch; CI's hive producer and the timeout-less `test`-job hive suite were green at the CI-failing head).

## What worked
- The named CI failure (`test` job at `db8fee90c9`) is fixed at `1881b9e7b9`: the OpenAPI types step (`dump-hive-openapi.py` + `gen:api` + `git diff --exit-code`) now passes, and every pytest step of the job passes locally.
- The `RuntimeError('Event loop is closed')` log noise did not reproduce: the full root suite exits 0 with zero such errors locally; the old job's exit 1 came from the OpenAPI diff step.
- All five ACs are pinned by behavior-real tests through real routes/stores (16 passed): one-decision rendering (AC1), approve all/prefix + deny cascade with exact `causation_id`/`correlation_id` events (AC2), correction delivered through a real chat turn + workspace isolation (AC3), server-refused 409 for undecided parent with `can_approve=False` driving the disabled control (AC4), durable history surviving `reset_decision_comms_cache()` with identical `decision_id`s (AC5).
- Architecture preserved: #2828 decision stream as outbox per Accepted ADR-081226-7248; no second store/stream/authority.

## What didn't
- Nothing new. The single local suite failure is environmental (wall-clock timeout), reproducible in isolation, unrelated to the branch (test file and cadence service untouched by this branch's diff).
- Residual (unchanged, accepted by 3 prior retros): no real-browser stacked-panel interaction spec; AC5 proven via SQLite reopen proxy, not a separate OS process.

## What might work next
- Optional evidence-strengthening only: a Playwright e2e spec seeding a 3-run stack and clicking the stacked controls; a subscript-based restart regression. Not defect-driven — merge can proceed without them.
- If CI re-reds on the hive coverage producer locally-relevant timeout: it is machine-speed variance, not content; do not weaken the gate.
