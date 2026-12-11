# ATTEMPT-RETRO — lane L17 (#17 EPIC M2-A), decomposition deliverable

## What I tried
- Snapshot-froze scope from `dispatch-context.json` (221 sources) + `manifest.json`; did not re-enumerate lists.
- Extracted epic #17 body/comments/timeline; found native hierarchy empty: `/parent` null, `/sub_issues` [] , `/dependencies/blocked_by` [].
- Read precedents `docs/planning/epic-2704-slices.md`, `epic-15-slices.md` to copy the required shape (state-at-base, slices, depends, cross-slice invariants).
- Queried live state for all 90 issue numbers named in the epic body via read-only `gh api` (85 closed / 5 open), plus #855, #860, #1061, #1182, #862, #1248.
- Verified code for each open/exit item: `tools/browser/guard.py`+`client.py`, `security/warden/detector.py`, `security/trust.py`, `security/resource_policy.py`, `runs/concurrency.py`+`runs/store.py`, `scheduling/admission.py`, `security/pg_strikes.py`, `services/registration_policy.py`, `services/username_registry.py`, `agents/spec/agent_spec.py:97`.
- Ran doc-consuming gates with system python3 (worktree has no .venv): check-security-inventory, check-compose-resources, check-doc-links, check-backlog-consistency, check-citation-status, check-retired-guidance, check-suite-inventory.
- Wrote `docs/planning/epic-17-slices.md` (7 slices) + `docs/planning/epic-17-slices.json`; validated JSON schema/slug/order programmatically.

## What worked
- Everything material was checkable locally. `check-security-inventory.py` → `OK: 67 cited paths resolve, 26 inventory rows match the code` (exit 0); `check-compose-resources.py` → `OK: 8 supported Compose profiles...`; doc-links/backlog/citation/retired-guidance all exit 0.
- Live `gh` state checks overturned the naive reading of the epic body: only #75, #155(→#855), #313 remain open, so the plan is written as proof/closeout + one real egress gap instead of ~50 phantom implementation slices.
- JSON validator: 7 items, keys exactly {slug,title,p}, kebab slugs, all present in the md in the same order.

## What didn't — and why
- `scripts/check-suite-inventory.py` exits 1: `ERROR extensions/reference-greeter/tests`, `ERROR extensions/reference-gallery/...`, `ERROR packages/maistro-ext-harness/tests`. Pre-existing/environmental (this worktree has no synced venv; `ls -d .venv` → exit 2), and a docs-only diff cannot alter pytest collection. Not caused by this change.
- `uv run ruff ...` unavailable here (no `.venv`, no `ruff` on PATH). Not blocking: `git status --porcelain` shows only the two new untracked docs, zero Python files changed.
- The manifest lists `"checks": []` and no `check-*.log` files exist in the job dir, despite the prompt saying deterministic checks were executed — nothing to read. Recorded rather than assumed.

## What might work next
- Supervisor: `uv sync --locked --extra dev` in this worktree if a later round needs pytest/ruff; the ext-package inventory ERRORs should be re-checked there before blaming the change.
- Slices 2 and 5 need real execution (Chromium binaries in CI, #860 soak) — verify `playwright install` absence in `.github/workflows/ci.yml` is still true at implementation time.
- #855's own body may contain residual acceptance bullets not in epic #17; read it directly in that implementation lane.
- If the epic hierarchy is ever reconciled natively (sub-issue API), Slice 7's metadata bullet becomes a verification step, not a fix.
