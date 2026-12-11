# ATTEMPT-RETRO — lane L943, job d2780c5f75d14f61acb9686129eca444 (implement / epic decomposition)

## What I tried
- Snapshot first: deliverables `docs/planning/epic-943-slices.{md,json}` already exist **at** the
  starting head (merged via PR #2581 = commit `efa17c26dd`), so a "write them fresh" pass can only
  ever produce `blocked:no-commit` — which is exactly how attempts 9b649c16 and 440cc95d ended.
- Re-executed every acceptance claim in the plan against head `47fe63e702` instead of trusting the
  Nov-29 baseline: `uv run pytest` on the four named test files; `uv run python` introspection of
  `PackId`, `InstallablePackRegistry.disable`, lifecycle vocabulary; the doc's own wiring grep;
  symbol/date checks (`git log -S`, `--diff-filter=A`) for every file:line the plan cites.
- Repaired the six real inaccuracies found (see "What worked") and added a
  "What moved since the 2026-11-29 baseline" section so the next reader can audit the re-check.
- Left `epic-943-slices.json` byte-identical on purpose and re-validated it against the contract.
- Gates: `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run python scripts/check-doc-links.py`, JSON contract script.

## What worked
- The plan's core thesis still holds at this head, now with harder evidence: `PackId("acme.sprint")`
  → `ValueError`; `InstallablePackRegistry` still has no `upgrade/remove/configure/preflight_upgrade/
  transitions`; `disable` still takes no `workspace_id`; the wiring grep still finds no pack surface
  on any route; `docs/extensions/lifecycle-proof.md:105` still says "stated above, not claimed".
- Corrections committed to `docs/planning/epic-943-slices.md` (143 insertions / 34 deletions):
  1. design baseline is **141 passed** (37 lifecycle + 104 registry), not 96 — verified by running it;
  2. `PackId` is a closed **eight**-member enum (M7-A15 cohort #2592/#2616 landed after the plan),
     not three — and the cohort is now the plan's strongest argument for S1;
  3. A4 evidence narrowed to the ids the lifecycle suite actually exercises (`PackId.PRODUCT/BOOK`);
  4. S4 rewritten to extend the **existing** governed router `maistro_server/api/extensions.py`
     (1495 lines, RequireAuth + workspace_access + `_actor` + typed `_http_error`) and the new
     host-side `GOVERNED_SEAMS` table, instead of describing a greenfield route set;
  5. S5 corrected: `PackProvenance` carries no asset id/version (it rides beside it at
     `packs.py:1101-1103`/`1136-1140`); the real gap is Run lineage, whose seam (`Run.provenance`,
     `runs/model.py:365`) and precedent (`creative_graph.py:300-316`, `dag_run_inspection.py:157-186`,
     `ExtensionAttribution`) already exist;
  6. S6's authoring item now points at `docs/extensions/README.md:26-53`, which already documents packs.
- All 16 file:line citations in the new text were checked with `grep -n`/`sed -n` at this head.

## What didn't
- No check-*.log files exist in the job directory (`ls: cannot access
  '/home/dev/maistro/jobs/d2780c5f.../*.log'`); `manifest.json` records `"checks": []`, so the
  consensus advice "reproduce the named failure from the logs" had nothing to read. The named
  failure was also not mine: attempt 440cc95d died on a provider 404
  (`This model is unavailable for free ... use this slug instead: qwen/qwen3.8-27b`).
- `uv run python -c "import maistro_design"` → `ModuleNotFoundError: No module named 'maistro_design'`
  even though pytest imports it. Workaround: `PYTHONPATH=packages/maistro-design/src uv run python ...`.
  Do not read the bare failure as "package missing".
- First bulk `edit` call failed on one non-matching `oldText` and the whole call is atomic —
  nothing applied. Retried with the wrapped text read back from the file.

## What might work next
- If this lane is re-dispatched: the commit exists (`docs/planning/epic-943-slices.md` at this
  branch head). The remaining "no-commit" risk is structural — report `MERGE-READY` for the docs
  repair, and do not invent JSON churn to look busy.
- If the owner wants S1 re-prioritised: the eight-pack cohort arguably raises its cost; that is an
  owner decision (`p` change in the JSON), not verifier/worker discretion.
- Cheap re-check for future baselines: `grep -c "async def test" .../test_pack_lifecycle.py`,
  `len(list(PackId))`, and the wiring grep — three commands that caught four stale claims.
- Do NOT touch `quality/*.json`, BACKLOG.md, or any `packages/` file: the brief allows only the two
  planning docs (this retro is the harness-mandated third).
