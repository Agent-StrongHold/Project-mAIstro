# ATTEMPT-RETRO — issue #2866 (pattern schema + BookMaker as importable data)

## What I tried
- Validation-only round at head `5e7b79ee66` (tree left by the prior round; job manifest `"checks": []`, no `check-*.log` files — ran the whole battery myself, no claim taken on trust).
- Fresh dispatch evidence (captured 23:09Z, after the last retro): PR #2859 still `open draft=true merged=false`; issues #2861/#2863/#2864/#2865 still `open` → external blockers persist; `origin/develop` still `48254f8d24` so no new sync was needed.
- Re-verified the seed claim independently: `bookmaker.json` seed `story_template_yaml` sha256 `b885181b5b6c423e` is byte-identical to `packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml` (5466/5474 B incl. trailing newline); test at `test_workspace_patterns.py:193` pins it against the repo file.
- Battery: `ruff check .` + `ruff format --check .` clean; 34/34 `test_workspace_patterns.py`; `check-suite-inventory.py` ok (5583 = 5549 + note's +34); adjacent suites module_registry/home_layouts/composition_runtime/home_routes (162) + project_composition (+62) = 224 passed, matching the note's evidence; `packages/maistro-core/tests/graph` 2610 passed/155 skipped; `check-api-route-contracts.py` OK (364 handlers, 0 canned); `check-conductor-permission-matrix.py` OK; full backend suite 5458 passed / 125 skipped (9:09) — identical to the prior round's numbers.
- Verified the DoD shell clause by diff: `git diff --name-only 48254f8d24..HEAD` touches no frontend/CSS/TS files.

## What worked
- Every locally provable acceptance criterion reproduces from scratch at this head: schema refusals against the real registry, authority-preserving import, verified byte-stable export incl. over HTTP (`test_workspace_patterns.py:659` asserts `exported.content == canonical_in`), drift refusals 409.
- The inventory note (`docs/testing/inventory-notes/2866-workspace-patterns.md`) checked out fact-accurate (delta, suite counts, scope note) — no edit needed, and cosmetic churn was prohibited.

## What didn't
- AC-4 (shell CSS tokens/geometry from #2859 + visual regression) remains unreachable: #2859 is still an unmerged draft in the freshest dispatch capture; shell work is outside this lane.
- DoD end-to-end (import BookMaker → finalized PDF → lossless re-import) stays sequenced behind #2863/#2864/#2865 (all open): live import honestly refuses 422 `UnknownPackage: canvas.studio` (pinned at `test_workspace_patterns.py:698`) until they register the named packages/widgets.
- No repairable defect surfaced — verdict stays BLOCKED for external reasons only, not code quality.

## What might work next
- Land #2859, then derive shell tokens/geometry (AC-4) and visual regression with canonical state.
- When #2863/#2864/#2865 register `canvas.studio`/`catalog.books`/`commerce.fulfillment` with the widget ids in `bookmaker.json`, the HTTP import door works with no further code — re-verify import goes green end-to-end.
- Move the seed's durable home from the import record into #2863's ProductTemplate store when it exists (consensus in 3/3 retros; documented in `workspace_patterns.py` module docstring).
