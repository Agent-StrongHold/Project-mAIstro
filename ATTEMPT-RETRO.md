# Attempt retro — lane L2828, repair/verify of #2828 (PR #2835) at a52c5a28dc

## What I tried
- Preserved the incoming uncommitted salvage (previous run died rate-limited) as
  `../incoming-2828.patch` before anything else; continued it rather than redoing.
- Verified the salvage fixes Codex P2 #3 (stale attention-row detail) the
  one-inbox-preserving way: `AttentionLedger.record` updates a row's detail on a
  detail-carrying repeat (`attention.py:123`), `record_decision` names the
  revision in the event detail (`decision_stream.py:256`); dedupe identity
  deliberately unchanged (one row per ask, no second inbox).
- Confirmed Codex P1 (approval transfer) and Codex P2 #2 (pending-record minting)
  fixed at HEAD: `_invalidate_stale_approvals` stamps `invalidated_by_revision`
  (`decision_stream.py:156`), `approval_applies` requires exact revision + no
  stamp; `get_decision_or_already_decided` no longer exists.
- Fixed two inventory-note inaccuracies: heading +12→+14, "five contract
  markers" → accurate marker description (`docs/testing/inventory-notes/2828-decision-stream.md`).
- Ran CI-exact gates on the final tree; drove the production CLI batch driver
  end-to-end for live AC evidence (`/tmp/2828-e2e.py` against
  `python -m maistro.fleet_comms` path, `cli._apply`).

## What worked
- exact-debt-ledger, all 3 CI steps with CI-exact args + `RATCHET_BASE_REV=origin/develop`:
  `check-ratchet-provenance.py` exit 0 (10 ratchets OK vs b51b303cfa),
  `check-shipped-surface-truth.py` exit 0,
  `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  exit 0 (1196/1196 reviewed, unclassified 0). The recorded failure was at old
  head 0841142dc3; current head clears it — no ledger amendment needed.
- Diff-coverage gate per CI mechanics: `coverage run --branch --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests/fleet_comms/`
  (82 passed) → `coverage xml` → `check-diff-coverage.py --base origin/develop`
  exit 0, all 4 changed src files ≥90% lines / 80% branches.
- `ruff check .` / `ruff format --check .` clean; suite inventory ok (20854, +14 note matches
  numstat: decision_stream 0→10, attention 8→9, cli 12→15, public_surface +0 net).
- Live E2E via production CLI: decide #1 "rejected … recorded"; decide #2 from
  worksurface "already decided"; corrective_result carries the reason verbatim
  plus "retry differently"; decision_audit replays the event; owner digest shows
  the decision on the one shared attention row (AC-1/2/4/6 evidence).
- Mutation gate: fleet_comms files absent from `quality/mutation-critical-files.json`
  → zero-overlap, gate not applicable to this diff.

## What didn't
- AC-5 (keyboard + screen-reader deciding from a worksurface) is UNVERIFIED
  in-repo: nothing proves it for the #2828 stream. `packages/hive-conductor/tests/e2e/`
  has a11y specs for the #2278/#1049 approval shells (workspace-approvals-shell,
  workspace-a11y, design-studio-keyboard) but none exercises #2828 deciding.
  Owner/downstream (Stronghold worksurface) evidence still required — matches
  2/3 prior retros.
- AC-2 remains boundary-level: `FleetComms.corrective_result` + `corrective_result`
  CLI op are the model-visible correction, but no graph-execution-loop (HITL
  fence) consumer records decisions during pauses. Deliberate: the registry is
  in-memory while durable-run settlement is multi-process; store-backed
  `DecisionStreamRegistry` (ApprovalStore pattern, `capabilities/approval_store.py:279`)
  is the prerequisite step.

## What might work next
- Store-backed `DecisionStreamRegistry` following the `ApprovalStore` protocol
  pattern (durable rows, verified-actor resolve, replayable) as its own commit,
  THEN wire a HITL/fence consumer so `corrective_result` reaches the lane's
  next turn inside graph execution.
- AC-5: an e2e spec in hive-conductor deciding a seeded #2828 ask from the
  worksurface via keyboard and asserting the accessible decision affordances,
  or explicit owner acceptance on the Stronghold worksurface.
- If CI re-runs exact-debt-ledger on the new head: expect green (proven above);
  do NOT amend `quality/vulture-baseline.json` without a failing gate.
