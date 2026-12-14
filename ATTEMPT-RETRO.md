# ATTEMPT-RETRO — #2889 salvage lane (auto-2889-2889-decomposition @ f7f4497819c0)

## What I tried
- Read dispatch-context.json (issue body + 12 comments), prior result.json, and the full `docs/planning/epic-2889-slices.md` + `epic-2889-slices.json` committed at HEAD f7f4497819c0.
- Salvaged the uncommitted edit to Slice 3 (zero-balance gate moved outside the admission spine, citing ADR-120826-2711 Decisions 2–3): verified it against the actual ADR text and the executed fitness gate before keeping it — it is evidence-based, not cosmetic. The original committed Slice 3 put balance checks inside `chat_admission.py`/graph admission, which the fitness gate forbids.
- Applied 3 targeted accuracy fixes: `graph/admission.py` → real `runs/admission.py` path (no such file exists); validation-checklist test path aligned with the salvaged Slice 3 (`tests/commercial/test_pre_admission_balance_gate.py`); Slice 6 shadow-price board marked "new in this epic" (no `quota_pacing` module exists in packages/*/src today, despite the owner comment saying "already computes").
- Validated: `uv run ruff check .`, `uv run ruff format --check .`, JSON contract check (7 items, exact {slug,title,p} keys, slugs match md), `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -x -q` (5 passed).

## What worked
- `test_commercial_ownership_boundary.py` (5 passed) proves the Pillar 7 blocking gate exists and forbids coin seams in the admission spine (`maistro/graph`, `scheduling`, `runs`, `tasks`, `orchestrator`) — the salvaged Slice 3 placement is enforced by CI, not just prose.
- CoinLedger protocol at `packages/maistro-core/src/maistro/protocols/coins.py:67` has exactly one method (`charge_usage`), matching the issue body and Slice 1's extension plan. JSON contract validates clean (7 slugs, P0/P1/P2).

## What didn't
- `graph/admission.py` and `fleet_ops/quota_pacing.py` referenced in the committed doc do not exist in-repo (real graph admission is `runs/admission.py` `admit_direct_work`); fixed the first, annotated the second. No other doc/path mismatches found among the 11 referenced production paths.

## What might work next
- Supervisor validates JSON and seeds the 7 slices into the backlog; implementation lanes pick up `wallet-balance-model` (P0) first.
- Slice 6 implementer should decide where the shadow-price board lives in-repo vs Stronghold side, since `fleet-ops/quota_pacing.py` is currently absent here.
- Slice 3 implementer must add a negative fitness assertion if the pre-admission gate ever drifts toward the spine; conformance rules go in `test_coin_ledger_conformance.py` (exists, referenced correctly).
