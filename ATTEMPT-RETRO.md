# Attempt retrospective — #2824 repair round (writer)

## What I tried
- Froze issue #2824, assigned worktree/branch, HEAD `3b448c31fb27`, base `b51b303cface`; initial tree clean. Read supplied check-0..4 logs and frozen dispatch issue body.
- Read ADR-033, ADR-093, accepted ADR-081226-69ee, SPEC-180, boundary implementation/tests, workflow, production install routes and loop callers.
- Ran `uv sync --locked --all-extras`; all three exact-debt-ledger steps with `RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94`: check-ratchet-provenance.py, check-shipped-surface-truth.py, check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'.
- Ran scoped bootstrap, boundary/reachability and Hive install tests; boundary, suite-inventory and model-egress gates; minimal-answers CLI JSON; ruff check/format and git diff --check.
- Updated `REPAIR-2824.md`, inventory evidence and this retrospective only. No demonstrated source/ledger defect: no speculative code, gate, grant or ledger edits.

## What worked
- All exact-debt-ledger steps pass at the assigned HEAD/base: 1196 reviewed Vulture findings, zero unclassified; provenance 56 consumers and reachability 75/75. Reported CI failure not reproduced.
- Bootstrap: 278 passed, 5 skipped. Focused boundary/reachability: 58 passed. Hive actual-app install tests: 3 passed, 32 deselected, no skips.
- Boundary passes (12 install/8 builders); inventories pass (283/7376); CLI prints parsed maistro_install_plan with shell_commands list. Both ruff commands and diff whitespace check pass.
- Empty source diff against frozen base for non-builders wizard modules and Hive install routes supports unchanged behavior for this slice.

## What didn't
- Full issue acceptance remains unmet: `packages/maistro-bootstrap/pyproject.toml:29` still points the CLI to maistro_bootstrap.cli; no relocated wizard parity is proven.
- Core `_builders_tui.py:192-202`, RSI `local_loop.py:815-816`, `__main__.py:561`, `contained_validation.py:87,159`, evolve example `builders_swebench_live.py:36-38` still import the loop.
- Model-egress gate passes but prints "REACHABLE_ESCAPE maistro_bootstrap.builders.responses_callable" and the same for model_selector; raw calls remain at responses_callable.py:583 and model_selector.py:186,231. Ledger rows cannot honestly be removed yet.
- Guessed Hive path read failed: "ENOENT: no such file or directory" for backend/app/routes/install.py; skipped, then located/read backend/routes/install.py.
- SPEC-180's old /plan HTTP requirement conflicts with existing regression test "test_install_plan_endpoint_retired"; no endpoint resurrected. Owner walkthrough/merged acceptance evidence unavailable locally.

## What might work next
- Stop repeating the already-green exact-debt-ledger repair; use this reproduction evidence to separate CI status from missing issue behavior.
- Sequence the sibling pack-driven lanes/governed-completion seam; migrate core/RSI/evolve consumers without introducing a competing execution authority.
- Relocate wizard with CLI/session parity, delete the unused loop, then prune only genuinely removed model-egress identities and run exact CI gates/inventories again.
- Owner must supply integration/merged-commit evidence and walkthrough. This local handoff is NEEDS-REPAIR for full #2824, not integration approval.

## Historical appendix — retro from origin/develop d1564fe1e2 (#2829 repair round, writer, job preserved on develop)
- Resolved the preserved develop-sync conflict (origin/develop b51b303cfa), 41-draft.md merged cleanly (`11ca101c4c`).
- Fixed a real missed gate: the two new POST `/pack-promotions/{request_id}/approve|reject` routes were in committed `openapi.json` but NOT in `packages/hive-conductor/frontend/src/api/types.gen.ts`; regenerated with CI's exact commands (`e30b67445b`).
- Proved `exact-debt-ledger` with CI's exact three steps (provenance exit 0; shipped-surface-truth exit 0; vulture 1196/1196 reviewed, unclassified 0).
- Acceptance suites: pack suites 101 passed; charter/recovery/replay 114 passed/18 PG-gated skips; PG legs on disposable pgvector:pg18: restart/replay 38, store/pack 82; pause-wakers 34; shipped-surface 45; hive backend full 5426; root tests/ 7123; maistro-core full 19422; durable_runs subtree 963. SAST bandit Medium+ 0; ruff clean; inventories match; frontend lint+build pass.
- Watch CI on `e30b67445b`; residual: pack proposal sources stay deterministic proxies until the pack contract issue lands; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout; always run PG legs on a disposable container, never the shared stack DB while `maistro-hive-conductor` runs.

## Historical appendix — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired in source at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment (+90 lines) validated with check-doc-links.py (0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.
