# ATTEMPT RETRO — lane L2936 (epic #20, Slice D5: explicit deferrals + final disposition)

## What I tried

- Froze scope to Slice 5 (`epic-20-d5-product-truth-semantics`, #2936): the retired plan's
  scope text (`git show 72cb96dd27^:docs/planning/epic-20-slices.md`) — deferral log, #96/#440
  truth, stale `#346`/`#347` and `#492` wording in `KNOWN-GAPS.md`, final #20 disposition.
- Re-derived state instead of trusting it: read 69 issues + 9 PRs with `gh issue/pr view`
  (capture 2026-12-20T11:13:24Z, read-only); grepped the tree for every KNOWN-GAPS claim.
- Found seven KNOWN-GAPS/release-notes claims the tree contradicts (not just the two the plan
  named): timezone column shipped (PR #266), resilience primitives wired (PR #2330),
  `PgCanvasStore` bound by the shipped lifespan (#851, so "503 in the shipped configuration"
  is false), "#286 lane" closed, "F3 (#302)" is an RSI issue, "#82/#103" closed, #325 decided.
- Wrote `docs/planning/epic-20-m3-b-disposition.md`: §1 disposition (#20 stays open; #93/#94/
  #95/#773 open, 16 closed, nested 4 closed), §2 deferral log D1–D20 (owner/target/evidence),
  §3 repairs, §4 extension rules, §5 verified references.
- Repaired `KNOWN-GAPS.md` (15 entries), `SECURITY.md`'s two `(#346)` owner cites, `docs/README.md`.
- Added `tests/test_epic_20_disposition_references.py` (12 node IDs) + inventory note (+12).
- Validation: ruff check/format clean; `check-doc-links` 0 broken; backlog, retired-guidance,
  security-inventory, release-consistency, shipped-surface-truth, adr-index, adr-status-language,
  durable-table-inventory, direct_effects, design-model-egress gates OK; suite inventory 7629=7629.
- Anchors: hive `test_version_negotiation/test_entra_*/test_degraded_mode_surface/
  test_canvas_model_egress/test_scheduler` 179 passed; core `test_llm_gateway_resilience_connect/
  test_node/test_retry_policy/test_exposure_mode/test_write_authority_conformance/api_versioning`
  178 passed; with a dedicated `pgvector/pgvector:pg18` (port 15936, `alembic upgrade head` → 080):
  `test_canvas_supported_path` 10 passed, task-restart/cross-replica/conformance 45 passed,
  0 PG skips; root README/doc gate tests 171 passed. Container removed afterwards.

## What worked

- Reading GitHub read-only per issue was cheap and decisive: it exposed that tracker #7 is
  OPEN again (the retired plan said closed) and that #93/#94/#95/#773 are reopened, which sets
  the disposition to "stays open" rather than the plan's "close when proof passes".
- The reference test fails for the right reasons: 14 defects on the pre-repair `KNOWN-GAPS.md`
  (`git show HEAD:KNOWN-GAPS.md`), and `cited but not in the verified-reference table: ['#1046']`
  / `cited paths that do not exist: [.../graph/n0de.py]` on a mutated copy of the doc.
- `check-suite-inventory.py --suite tests` ran locally in 13 s, so the `tests/: +12` note is
  measured, not hand-waved.

## What didn't

- Slices #2932–#2935 had landed nothing, so §2 was seeded from my own re-proof; append-only (§4).
- No `check-*.log` verifier files exist in the job directory; ran the battery directly.
- Playwright e2e specs (`degraded-mode.spec.ts`, `design-studio-truthfulness.spec.ts`) were
  verified present on tree, not executed in a browser stack — that deployed-stack proof is
  itself the deferred residual (D5), not something this docs lane can discharge.
- Left untouched on purpose: `ADR-082126-f69c`'s stale "timezone column: Not yet" row (ADR
  edit outside the slice; recorded in KNOWN-GAPS + D7), `SECURITY.md:35` and `README.md:208`
  `(#346)`/`(#347)` tokens on skill-scanning claims (outside the three controls; flagged in §3).

## What might work next

- Owner review of D1–D20: eleven rows are "Unassigned under #449" because their cited owner
  issues closed (#91/#1690, #97, #63/#668, #333 chain, #82/#103, #492, #1195/#55, #325); each
  needs a dedicated issue filed before its KNOWN-GAPS entry can close.
- When #2932–#2935 land, append their residuals as D21+ and add new refs to §5 in the same
  commit (the test enforces both).
- A one-line ADR follow-up: flip ADR-082126-f69c's timezone row to "Shipped (PR #266)".
- Verify the skill-tier/skill-scan claims behind `SECURITY.md:35` and `README.md:208` before
  repairing their `#346`/`#347` tokens the same way.

---

# Attempt retrospective — lane L3115 (epic #3115 decomposition)

## What I tried
- Inspected job dir `/home/dev/maistro/jobs/773b50dc6c01400b99f3a65ad64ae641`: no `check-*.log` files exist (prior attempt died on a gemini provider 400 before any checks; prior `result.json` shows `checks: []`).
- Parsed `dispatch-context.json` (37 sources): epic #3115 body/ACs, sub-issues #3123/#3124/#3125, refs #3114/#62/#53/#459/#3113.
- Grounded every slice in code at head 0857318467: `canonical_store.py` (list_hitl_due 1271-1311, `_CANDIDATE_PAGES` L86, `TERMINAL_SETTLE_QUIET_PERIOD` L82, generic diagnostic 770-775, `terminal_recovery_event` 813-822), `fair_scan.py`, `continuation.py`, `recovery.py`, `attempt_executor.py`, ADR-081226-7248, shipped reachability in `hive-conductor/backend/routes/hitl.py:728`.
- Wrote the two contracted deliverables only: `docs/planning/epic-3115-slices.md` + `docs/planning/epic-3115-slices.json` (5 slices; existing #3123/#3124/#3125 mapped as reconciles-with owners, plus evidence and closeout slices for epic ACs 2 and 3). No product code touched.
- Validation: JSON contract check (5 items, exact `{"slug","title","p"}` keys, kebab slugs, P0-P3), line-anchor grep verification, `uv run python scripts/check-doc-links.py` (900 md files, 0 broken links).

## What worked
- One-shot context extraction from the cached dispatch JSON made zero GitHub API calls necessary.
- The head already contains partial fixes (`_CANDIDATE_PAGES`, quiet period, fair_scan), so slices are framed as proof-first, matching each sub-issue's "required skipped cases cannot establish completion" language.
- `check-doc-links.py` passed both before and after citation fixes.

## What didn't
- The prompt's "check-*.log files" do not exist for this lane — nothing to reproduce; recorded instead of guessing scanner findings.
- Issue line refs point at develop `0c2de7f5`; two of my first-pass citations were off by ~12 lines and were corrected against the head file.

## What might work next
- Supervisor: seed the 5 JSON slices into the backlog, then reconcile each against its existing GitHub owner (#3123/#3124/#3125) per `epic-3115-slices.md` §2 to avoid duplicate issues.
- Implementation lanes: start with slice 1 (`epic-3115-fair-deadline-progress`) and slice 2 in parallel; reuse `fair_scan.py` and #459's PG harness rather than new fixtures.
