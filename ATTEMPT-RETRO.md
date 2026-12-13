## What I tried

- Verification round at `dfedae5685` (prior attempt's head; no check-*.log files were supplied in the job directory, so all evidence below is re-executed here).
- Re-ran the full battery: `uv run ruff check .` / `ruff format --check .` clean; full `packages/hive-conductor/backend/tests` 5434 passed / 122 skipped (+3 skipped in `test_evolution_restart_replay_pg.py`, Postgres-gated); CI-argv mypy (10 packages) "Success: no issues found in 1216 source files"; route contracts 365 handlers; durable tables 136; suite inventory 21/21; cross-package imports; permission matrix; principal-identity 0; doc links; test duplicates; typed-client "none new".
- `scripts/check-ratchet-provenance.py` **failed**: `check-lifecycle-provenance.py` — "invalid transition 'Accepted' → 'Accepted' in history: NEW lifecycle violation absent from trusted base" on ADR-113026-8c41. The prior attempt had recorded the 2026-12-13 amendment as a third `Accepted` front-matter history row and bumped `accepted:` to 2026-12-13.
- Fixed ADR-113026-8c41 to the repo's amendment convention (ADR-082526 pattern): body blockquote + decision-history entry carry the amendment; front matter keeps `accepted: 2026-12-01` and the two-row `Proposed → Accepted` history. Synced the ADR-INDEX `Accepted` column back to 2026-12-01.
- Removed the accidentally duplicated module-level `_MessageRows` / `_message_rows_provider` block from `packages/hive-conductor/backend/services/attention.py` (a diff artifact of the prior attempt's attention change).
- Re-verified acceptance substance myself: charter AC-1..AC-9 tests resolve the delegated `workspace-agent:` principal through real `resolve_project_authorization` and real canonical admission (AC-5 asserts `run.actor_principal_id` + `workspace_id`); generation-stack tests drive real `run_canonical_evolution_cycle` admissions (canonical `parent_run_id` edge + `post_terminal_child` fact, `runs/` guard untouched — diff vs base is empty), real decision stream (first-wins/audit/correction), real `run_loop` gate, real routes (403/404/409); manual/cadence separation (AC-8) real.

## What worked

- The lifecycle repair is minimal and convention-following: `check-lifecycle-provenance.py` now reports "0 accepted lifecycle violation(s) -> 0 current", `check-ratchet-provenance.py` full battery OK (adr-status-language, citation, promotion-surface, reachability, shell-execution, contract-markers, enumerations, lifecycle), `check-adr-index.py` OK, `check-adr-status-language.py` ok, registry `lint . --strict` 460 files 0 errors, `tests/tools/test_lint_lifecycle.py` 17 passed.
- Attention edit regression-checked: attention-projection + generation-stack + charter suites 52 passed; full suite green after the edit.

## What didn't

- First ratchet run exposed the real blocker (above) — the prior round's "ADR gates green" claim did not hold at this head; fixed by evidence, not by weakening anything.
- `uv run mypy` with no args is not the CI invocation (errors out with "Missing target module"); CI's argv lists the 10 library package src dirs — used that.

## What might work next

- Compose a durable decision-stream store into the hive registry (open #2828 composition work) so generation decisions survive restarts cross-process; semantics are proven on the real stream API, and the inventory note records this as the verification limit.
- Add a two-cycle pack-search test proving `run_canonical_pack_search_cycle`'s `parent_run_id` linking (same admission seam as the proven tournament path).
- Once #804's delegation machinery lands, swap the membership-grant-only delegation check for the canonical delegation record it defines (no behavior change expected).
