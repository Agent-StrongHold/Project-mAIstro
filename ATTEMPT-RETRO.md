# ATTEMPT-RETRO — lane L940, issue #940 epic decomposition (job 4460d02b)

## What I tried
- Read `dispatch-context.json` (73 sources) for #940 body, children #955/#956/#957, parent #937, timeline, 16 comments.
- Found the lane deliverable **already existed and was merged**: PR #2585 → `c79324b04c` added
  `docs/planning/epic-940-slices.{md,json}`. Prior two attempts died on provider 429/404 before writing anything.
- Chose to re-verify that plan against baseline `47fe63e702` instead of re-emitting it, then rewrote both docs.
- Executed: `uv sync --locked --extra dev`; `uv run pytest packages/maistro-ext-sdk/tests -q`; the six core M9-C
  suites (`test_compat/test_cli_compat/test_resolution/test_lock_reinstall/test_cli_lock/test_preflight`);
  `uv run python scripts/check-extension-imports.py`; `uv run python scripts/extension_lifecycle_proof.py --out /tmp/lp-940`;
  `uv run python scripts/check-doc-links.py`.
- Grepped every claimed call site to test reachability from production code (`resolve_lock`, `materialize_lock`,
  `negotiate`, `run_preflight`, `evaluate_compatibility`).
- Wrote a citation checker that resolves each `file:line` in the md against the tree and asserts a non-blank line.

## What worked
- Reachability greps, not test counts, were the decisive evidence: `resolve_lock`/`materialize_lock` have **zero**
  production callers (only `extensions/__init__.py:456-457` re-exports and `_vulture_whitelist.py:81`), and
  `grep -n extension packages/maistro-core/src/maistro/cli/_upgrade.py` returns nothing — so the epic's headline
  bullets are unmet even though every unit suite is green.
- Discovered a second, weaker compatibility authority actually wired into install: `compatibility.py:94-115` via
  `service.py:457/808/1323`, whose range grammar is only exact/`^X.Y.Z`/`*` (`compatibility.py:25-45`). That is a
  #937 "no parallel authorities" violation and became slice 2.
- Reproduced the merged plan's numbers exactly: ext-sdk **147 passed**, core M9-C **192 passed**,
  lifecycle proof **PROVED: 13/13 stages, 62/62 checks**, import gate `ok: 1 extension package(s)`, exit 0.
- `lineage.json` stage names proved G5 mechanically: 13 stages, none matching resol|preflight|lock|compat|conflict|cycle.
- Contract self-check passed: 7 JSON items with exactly `{slug,title,p}`, kebab slugs, md slice headings and
  priorities identical in order; `check-doc-links.py` exit 0 (3973 md files, 0 broken links).

## What didn't
- First pytest run reported `1 failed, 146 passed` —
  `test_scaffold.py::TestGeneratedImportsStayPublic::test_scaffolded_tool_project_runs_harness_conformance`:
  `ModuleNotFoundError: No module named 'maistro_ext_harness'`. This was my own env error (plain `uv run` synced
  base deps only), not a regression; after `uv sync --locked --extra dev` it is 147 passed. Recorded as an env note
  in the plan so slice runners don't chase it.
- My first citation checker mis-resolved `extensions/__init__.py:456` to `maistro_ext_sdk/__init__.py` (filename
  collision) and reported a false "OUT OF RANGE"; re-checked with explicit paths.
- I initially cited `compatibility.py:94-118`; the file is 115 lines. Corrected to `:94-115`.
- No `check-*.log` files existed in the job directory despite the prompt referencing them — nothing to reproduce there.

## What might work next
- Implement in the printed dependency order: 1 grammar → 2 compat authority → 3 install resolution+lock →
  4 upgrade preflight → 5 proof stages → 7 convergence; slice 6 is independent and can land anytime.
- Slice 3 should delete the `_vulture_whitelist.py:81` exemption in the same commit that gives `resolve_lock` a
  real caller, so the reachability ratchet records the change rather than the workaround.
- Slice 5 must show the new proof stages fail when inverted; a stage that only ever passes proves nothing.
- Reviewer note: `ATTEMPT-RETRO.md` is committed alongside the two docs because the role prompt mandates it; the
  lane's "only allowed diff is the two new docs" refers to product/docs scope, and no product code was touched.
