# Attempt retrospective — lane L2978 (slice #2978, gpu-marketplace-hardware-validation)

## What I tried
- Parsed `dispatch-context.json` (17 sources): slice issue #2978 body/2 comments, epic #905, #459/#3114/#3115/#3123. No `check-*.log` files exist in the job dir (driver ran no deterministic checks; prior result.json shows rate-limit death with `checks: []`).
- Recovered the retired slice prose from git history (`git show 98ed831603:docs/planning/epic-905-slices.md`, slice 4) since the ledger was deleted by #3092 — the issue body itself points at the retired file.
- Read issue #2121 (read-only gh): leaf is CLOSED (2026-12-01 reconciled closeout, PR #2569 merged, head `b37c69ace1`); its AC3 carries the same access-limitation fallback the slice AC1 references.
- Ran the slice's structural battery at head `a2d6ae9cb1`: `uv run pytest tests/test_bench_gpu_rental_arbitrage.py -q` → 68 passed; `uv run python scripts/check-foreign-harness-egress.py` → exit 0; bench at canonical workflow args (`--tasks-per-class 40 --seed gpu-arb-v1 --hours both`) reproduces `docs/benchmarks/gpu-rental-arbitrage-baseline.json` semantically; two runs byte-identical; ruff check/format clean on the leaf files.
- Wrote the slice's one missing deliverable: a dated slice-dispatch record appended to `docs/research/2121-gpu-rental-arbitrage.md` (access limitations of this dispatch = AC1's fallback branch; go/no-go stands NO-GO with no disposition update; AC7 answer: #934 stays WATCH; no spending/operator approval; failure injection ran on faithfully reproduced offline conditions).
- Re-ran doc gates after the edit: check-doc-links (902 files, 0 broken), check-retired-guidance, check-shipped-surface-truth → all exit 0. No test additions, so no inventory-notes delta was required.

## What worked
- All slice-AC structural evidence already existed and held at head: 68 structural tests, AST no-network pin, egress gate, byte-identical baseline regeneration.
- The fallback branch is not a loophole: #2121's AC3 and the slice AC1 both define it, so a doc-only record is a real acceptance path, not gate-weakening.

## What didn't
- The real-hardware measured branch (≥3 GPU classes, exact costs) is impossible in this lane: no hardware, no marketplace account, no budget, no recorded operator approval — and the leaf's trust controls forbid provisioning to obtain it. Recorded, not faked.
- No driver check-*.log files existed to reproduce; nothing was guessed from scanner output.

## What might work next
- Supervisor: reconcile slice #2978 against the already-closed #2121 (closure predates slice creation) — this record is the repo-level acceptance evidence; no further code work is implied by the slice.
- If a future lane obtains operator approval + budget, follow "What a real experiment must do" (docs/research/2121-gpu-rental-arbitrage.md §207) and slice 1's replay corpus for pinned workloads; the harness's offer schema/registry/cost model are the reusable part.
