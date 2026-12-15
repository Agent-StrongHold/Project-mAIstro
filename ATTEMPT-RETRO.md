# ATTEMPT-RETRO — #2892 paid-work marketplace lane (L2892), develop-sync + fresh-validation round

## What I tried
- Snapshot: one item — issue #2892 at `auto-2892-2892-paid-work-marketplace-customers-pay`, starting head `08f9b82392` (clean). Prior job `7765742b` died at model dispatch (429 GLM-5.3-FlashX) before doing anything, so I re-derived all evidence from scratch instead of trusting its result.json.
- Read dispatch context: linked PRs #2869/#2879/#2895/#2897/#2898/#2905 all closed; the branch already carries the full marketplace implementation (models/service/__init__, 36-test suite, inventory note) from prior rounds.
- `git fetch origin` → `origin/develop` moved `2d35c37280` → `b186f8b8f5` (#2901 stacked dependent-Run decisions). Per the dispatch block-resolution instruction, merged it: sole conflict `ATTEMPT-RETRO.md` (both lanes keep their own retro; kept ours, rewrote at end); `quality/stale-baseline-inventory.json` auto-merged into branch's `derived_from_commit` + develop's `sha256` — provenance verify reproduces it. Merge committed as `5f8906af46`.
- Re-ran the CI-exact battery fresh at `5f8906af46`: ruff check + format (8041 files, 0); pytest marketplace 36 / marketplace+skills 66 / wallet+commercial-boundary 48 / merged-in `tests/test_capture_baseline_provenance.py` 37; 10 AC-mapped tests by name; reachability (75/1630), dispositions (28 groups), ratchet provenance (60 consumers), shipped-surface `--require-clean`, stale-baselines (3 artifacts), suite inventory (21 suites), backlog consistency, `capture-baseline-provenance.py --mode verify`, `mypy --strict packages/maistro-core/src` (930 files) — all exit 0.
- Wheel gate with CI's exact two steps: per-package `uv build "$p" --out-dir dist/` loop → 12 wheels; `verify-wheel-imports.py --dist dist/ --python 3.12` → all import from clean venv (`maistro.marketplace` on `CORE_PUBLIC_SURFACE`). First build attempt failed only because I passed multiple SRC args to `uv build` — CI's loop form is the correct argv.
- CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) → exit 1, identical 1195 → 1241 (+46) signature, all `maistro.marketplace`.
- Updated `docs/testing/inventory-notes/2892-paid-work-marketplace.md` with this round's log (append-only; `inventory-delta` unchanged, +36); no test/source/ledger edit.

## What worked
- The dispatch instruction to resolve the develop sync in-round was correct and sufficient: merge `b186f8b8f5` landed cleanly (one retro conflict, one auto-merged provenance row that `capture-baseline-provenance.py --mode verify` re-derives as real — exit 0), and every other gate stayed green at `5f8906af46`, including the merged-in #2901 code (`fleet_comms/decision_store.py` changes did not disturb reachability/mypy).
- Quality-ledger discipline check: `git diff --numstat origin/develop HEAD -- quality/` = exactly 1 row (the provenance re-capture); no grant rows added branch-side; two-merge rule respected.
- Evidence precision: `origin/develop`'s `quality/vulture-baseline.json` is untouched by `b186f8b8f5` and `quality/ratchet-authorizations.json` has zero marketplace rows — the blocker is current, not stale.

## What didn't
- The vulture gate cannot pass in-lane: 46 new identities (24 pydantic-declarative-field, 6 dataclass-declarative-field, 14 core-public-api-surface, 2 protocol-and-adapter-port) require a reviewed grant landed on `develop` first; in-branch `--update` cannot authorize it and deleting the public surface would delete the deliverable. Verbatim gate error: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first."
- AC1–AC4 remain library-seam-verified only (money/delegation/bench/Phantom are test fakes; no process entry point imports `maistro.marketplace`). Converting them to production evidence needs the #2888/#2890/#2891 adapter slices, none merged.

## What might work next
- Owner/reviewer lands the reviewed 46-identity vulture grant on `develop`; this branch then re-runs the gate green with zero branch-side edits (the branch's ledger is already identical to develop's except the sanctioned provenance row).
- When #2888/#2890/#2891 land their adapters, wire `create_marketplace_service` at a real process entry point (preserving Goal→Graph→Run→NodeRun→Attempt and the one-commercial-ledger boundary) and add integration tests + inventory delta.
- Do not re-attempt: in-branch vulture repair, deleting public surface, or a second money ledger (proven wrong/prohibited across 3+ retros).
