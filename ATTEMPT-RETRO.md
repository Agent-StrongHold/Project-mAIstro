# ATTEMPT-RETRO (merged resolution) — retros from two decomposition lanes

---

# ATTEMPT-RETRO — lane L8, issue #8 decomposition (auto-8-8-decomposition)

## What I tried
- Read dispatch-context.json (epic #8 body, 28 comments, initiative #450, all ten
  epic bodies #21–#26/#104–#107) — 3 prior attempts all died on provider 429s
  before doing work, so started fresh.
- Core REST was exhausted (0/5000); used 1 read-only GraphQL query to fetch
  number/state/title for 29 child issues (#8, #450-track, all epics + children).
- Code-verified landed M4 substrate at head 47fe63e: promotion contract
  (ADR-100126-a9c4 Accepted, tests/governance/), verdict parsing
  (evolve/benchmarks/scoring.py #852), fitness ownership (fitness.py #853),
  curriculum gates (curriculum.py + SPEC-282 Proposed), registry retrieval
  (maistro_registry/retrieval/ + 5 test files), verification suites
  (tests/graph/verification/ + ADR-101726-e4bb Proposed), working-log PG twin
  (migration 072 + pg_store.py — #105's documented gap closed at this head),
  Codex provider (#822). Confirmed #107 has no snapshot/fork substrate.
- Wrote docs/planning/epic-8-slices.md (7 slices, dependency order, per-slice
  scope + acceptance criteria + reconciliation notes) and docs/planning/
  epic-8-slices.json (7 items, exact {slug,title,p} schema).
- Validated: JSON schema + slug agreement; every cited repo path and relative
  ADR link resolves; `uv run ruff check .` and `ruff format --check .` pass;
  diff is exactly the two new docs.

## What worked
- GraphQL for issue states when REST was rate-limited (1 call, no mutations).
- Grounding the plan in code: several issue bodies describe gaps already fixed
  at this head (e.g. #105's SQLite-only wiring); inspecting the tree prevented
  planning already-done work.
- Matching the established sibling format (epic-15/epic-2704 slice plans).

## What didn't
- Nothing failed this attempt. Pre-existing ruff noqa warning on
  packages/maistro-core/src/maistro/graph/nodes/discovery_source_fetch.py:67
  is at the base head, not introduced by this diff (docs-only).

## What might work next
- Supervisor validates the JSON and seeds slices into the backlog; epic owner
  reviews the PR. Slice 1 (m4-gate-a-acceptance, P0) is the critical path:
  all Gate A children are closed, so it is epic-level side-path certification.
- Epic-level acceptance boxes on the ten open epics and per-child evidence
  inside closed issues were NOT verified (GraphQL captured state only) — the
  plan's slices re-derive evidence from the tree deliberately.

---

# ATTEMPT RETRO — lane L905 (epic #905 decomposition)

## What I tried
- Inspected job dir: no check-*.log files exist (prior attempt died at launch on provider credits — verified in `/home/dev/maistro/jobs/91f8688a003e4664a146e62a06202b46/result.json`, failed in ~2s before any work).
- Extracted issue #905 body + 33 comments + timeline + one-hop issues (#879/#934/#935/#2121) and PR #1967 evidence from `dispatch-context.json` via python (6 MB file).
- Fast-forwarded branch `47fe63e7` → `dd522528d2` (declared develop base; ff-only, non-destructive).
- Verified seams at base: `CostAwareRouter` (providers/router.py:22), `InvocationUsage` has NO duration field (capabilities/invocation.py:112) — the #914 telemetry gap still holds; `RateLimitCoordinator` now has a gateway consumer (llm_gateway.py:62) — the 905 note's "zero consumers" claim is stale; `quality/model-egress.json` = 16 rows; ADR-079 still Proposed; `ModelMetadata` has no quantization field; harnesses exist: `scripts/bench_fleet_routing.py`, `scripts/bench_gpu_rental_arbitrage.py`, `packages/maistro-rsi/tests/test_m8f2_caching_batching_research.py`.
- Read leaf dispositions: #934 WATCH, #935 WATCH, #2121 WATCH/NO-GO — all INCUBATE triggers require real-infrastructure evidence.
- Wrote `docs/planning/epic-905-slices.md` (6 slices, dependency order, per-slice scope + acceptance criteria) and `docs/planning/epic-905-slices.json` (exact {"slug","title","p"} schema). No product code touched.

## What worked
- Everything. JSON validated (6 items, unique slugs, exact keys, P1–P3); md slice sections cross-checked against JSON order; `check-doc-links.py` → 0 broken; `check-backlog-consistency.py` → OK (167 items); `ruff check`/`format --check` clean; `git status` shows exactly the two new docs.

## What didn't
- Nothing blocked. Minor: `ruff` prints a pre-existing invalid-noqa warning on `packages/maistro-core/src/maistro/graph/nodes/discovery_source_fetch.py:67` — unrelated, untouched.

## What might work next
- Supervisor validates the JSON and seeds the 6 slices into the backlog; owner reviews. Slice 1 (`invocation-replay-telemetry`) is the keystone — the epic's "measure real workloads" contract is unreadable without realized-latency telemetry on `InvocationUsage`.
