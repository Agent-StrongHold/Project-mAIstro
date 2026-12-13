# Attempt retro — lane L2828, CI-gate repair round at merged head 634cb6fd52 (PR #2835)

## What I tried
- Salvaged the inherited mid-merge develop sync (MERGE_HEAD c205346872, #2836 bootstrap split; conflict: ATTEMPT-RETRO.md only): resolved keeping the L2828 retro primary with #2824/#2829/L41 retros as labeled appendices; committed merge 634cb6fd52; quality/ ledgers numstat-verified untouched.
- Reproduced all four named CI failures at 5d6d09c33e, then fixed each and re-ran the named gate with CI's exact argv:
  - durable-table inventory (test + coverage jobs): added `decision_stream_records` and `decision_stream_audit` to quality/durable-table-retention.json (134 -> 136, SQLite-only/audit/undecided/#325, INSERT-only precedent-following) -> check-durable-table-inventory.py "ok: 136", tests/test_check_durable_table_inventory.py 37 passed.
  - frontend-typed-client (lint-and-type-check job): base-drift failure cured by the develop merge -> CI command exit 0 "none new"; mypy with CI's exact 10-package argv "Success: no issues found in 1107 source files".
  - SAST/Bandit: 3 Medium+ B608 in fleet_comms/decision_store.py (f-string SELECTs interpolating the constant column list, all data already parameterized) — refactored to prebuilt module-level SELECT literals (_SELECT_DECISION_SQL, _SELECT_STALE_APPROVALS_SQL), no nosec suppression -> bandit CI argv Medium+ 0, semgrep CI argv 0 findings, gitleaks c205346872..634cb6fd52 no leaks.
- Re-proven debt gates at merged head: ratchet-provenance + shipped-surface-truth (RATCHET_BASE_REV=origin/develop) exit 0; vulture CI argv exit 0, 1196/1196, no ledger amendment; ruff check + format --check (7966 files) clean; suite inventory 21/21 ok; fleet_comms 90 passed; decision_store.py 62/62 statements = 100% covered.
- Appended round evidence to REPAIR-2828-NOTES.md; no test-count changes so no inventory note needed.

## What worked
- The develop merge resolved the typed-client ratchet without any frontend edit — the CI failure was base drift, exactly the pattern the lane brief names ("if it was a develop sync conflict: fetch origin, merge origin/develop").
- The B608 fix is structural, not cosmetic: the statements are now literals, so bandit has nothing to flag and no suppression debt was minted (vulture stayed 1196/1196).
- The ledger entries follow the file's own precedent for INSERT-only audit stores (capability_approvals, learning_stage_transitions): undecided/#325, honest notes.

## What didn't
- AC-5 (keyboard/screen-reader worksurface deciding + owner walkthrough) and AC-6 (Workspace attention projection — no second inbox) remain UNVERIFIED: hive-conductor still has zero FleetComms references (grep-proven this round), and no worksurface composes the stream. Three consecutive retros agree these need the Workspace integration + owner walkthrough; they cannot be closed by CI repair from this lane.
- The coverage-gate and SAST-composite CI failures were pure dependency-propagation of the durable-table/bandit failures; no separate defect existed.

## What might work next
- Project the decision stream into the Workspace inbox: have `backend/routes/attention.py` / HITL routes read the same durable rows (extend, do not fork, the #1049 authority), then prove two surfaces — chat and a worksurface route — deciding one row.
- Add a keyboard/screen-reader worksurface scenario against that row (existing hive frontend a11y suite patterns) and obtain the owner walkthrough the issue demands.
- If CI re-runs on this head: all previously failed checks should pass; integration-scope jobs (docker-build, hive-conductor-e2e) remain locally unproven as before.

## Historical appendix — L2828 prior round (durable stream + corrective delivery, head 6031a4cb9d, retro recorded at 5d6d09c33e)
- Repaired AC-1/AC-4: new `fleet_comms/decision_store.py` (SqliteDecisionStreamStore, BEGIN IMMEDIATE + UNIQUE(kind,subject,revision), audit table) behind the same decide/get/audit protocol as the extracted MemoryDecisionStreamStore; registry takes `store=`, CLI takes `--decision-store`. AC-2: `run_envelope` appends decision-stream op echoes under `## Decision stream` (envelopes without stream ops render byte-identically).
- 8 tests added (cross-root one-outcome, restart replay, cross-root invalidation, rollback degenerate path, memory-default pin, corrective delivery, digest shape, two real CLI subprocesses sharing one store) + inventory note `2828-decision-stream-durability.md` (+8). Two subprocesses share one outcome; corrective fetch across processes carries the reason verbatim.
- Gates at 6031a4cb9d: ruff clean; fleet_comms 90 passed; suite inventory 20862 ok; diff coverage vs merge base d1564fe1e2 ok (90% lines / 80% arcs); exact-debt-ledger 3/3 PASS at 1196/1196; sqlite3.Row `row_factory` shortcut replaced with the canonical `cursor.description` column-dict pattern to avoid minting vulture debt.

## Historical appendix — retro from origin/develop c205346872 (#2824 salvage + develop-sync round, writer, job d08f4b77bbc7)
- Salvaged the preserved mid-merge develop sync: `MERGE_HEAD` was `origin/develop` (`d1564fe1e2`, #2841 pack search) with one unmerged path. Resolved `ATTEMPT-RETRO.md` by keeping this lane's retro primary and the incoming #2829 / L41 retros as labeled appendices; committed merge `5bb8cea87f` (all #2829/#2841 content staged cleanly, nothing discarded).
- Re-proved `exact-debt-ledger` (the assigned CI gate) with CI's exact argv at merged head `5bb8cea87f`, `RATCHET_BASE_REV=origin/develop`: `scripts/check-ratchet-provenance.py`, `scripts/check-shipped-surface-truth.py`, `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — all exit 0 (1196/1196 reviewed, unclassified 0, 56 provenance consumers, reachability green).
- Re-proved the named root tests: `tests/test_check_bootstrap_boundary.py tests/test_check_reachability.py tests/test_reachability_baseline_identity.py tests/test_check_required_checks.py` → 130 passed; `packages/maistro-bootstrap/tests` → 278 passed/5 skipped; Hive `test_api.py -k install_` → 3 passed; boundary gate OK (12/8); model-egress OK (16 callers); suite inventory OK; ruff check + format --check clean; SPEC-180 CLI `--json` probe parsed `maistro_install_plan` (kind=maistro_install_plan, 5 shell_commands).
- Re-verified the criteria-2 blocker against the NEW base: 0 of 104 base vulture grants touch bootstrap/install; banked wizard identities live at `maistro_bootstrap/...` paths (`delivery.py::PINNED_IMAGES`, `session.py::get_session_defaults`, `bootstrap-builder-surface` regex pins bootstrap paths); `_enforce_trusted` reads baseline+authorizations from the merge base → relocation renames rows into unauthorized new debt; grant must land on develop first (two-merge rule), which this lane cannot do.
- Criteria 2-4 remain unmet and structurally blocked: relocation = renamed banked vulture identities = unauthorized new debt under the two-merge rule; no grant may be edited in this lane; no governed-completion seam exists to migrate consumers onto.
- Next: land a reviewed vulture grant on develop covering the wizard identities' post-relocation paths, then relocate the wizard to `packages/maistro-install` (SPEC-180 parity tests move with it); migrate core/RSI/evolve consumers off `maistro_bootstrap.builders` after the sibling lanes issue lands; re-run hosted CI on PR #2836 at this lineage.

## Historical appendix — retro from origin/develop d1564fe1e2 (#2829 repair round, writer)
- Resolved the preserved develop-sync conflict (origin/develop b51b303cfa), 41-draft.md merged cleanly (`11ca101c4c`); fixed regenerated `types.gen.ts` gap for the two pack-promotion routes (`e30b67445b`); proved exact-debt-ledger + full acceptance suites (hive backend 5426, root tests/ 7123, maistro-core 19422; PG legs on disposable pgvector:pg18); SAST Medium+ 0; frontend lint+build pass.
- Residual: pack proposal sources stay deterministic proxies until the pack contract issue lands; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout (retirement 2027-03-31); run PG legs on a disposable container, never the shared stack DB while `maistro-hive-conductor` runs.

## Historical appendix — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment validated (check-doc-links.py 0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.
