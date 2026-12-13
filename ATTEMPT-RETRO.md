# Attempt retro — lane L2828, repair/verify of #2828 (PR #2835) at 90d8a1d2ab

## What I tried
- Resolved the inherited develop-sync merge of origin/develop (d1564fe1e2): only conflict ATTEMPT-RETRO.md, resolved keeping the L2828 retro primary with develop's #2829 retro as a labeled appendix; quality/ ledgers numstat-verified intact (commit 9003bebee3).
- Re-proved the named CI gate `exact-debt-ledger` with CI's exact three steps (RATCHET_BASE_REV=origin/develop): provenance exit 0, shipped-surface exit 0, vulture 1196/1196 unclassified 0 — at the merge head and again at the final head. The recorded failure at 0841142dc3 is stale.
- Re-verified the prior round's counterexamples at this head myself: two FleetComms roots accepted approved/rejected for one ask; a fresh root had zero audit events; `run_envelope` discarded the corrective_result echo.
- Repaired AC-1/AC-4: new `fleet_comms/decision_store.py` (SqliteDecisionStreamStore, BEGIN IMMEDIATE + UNIQUE(kind,subject,revision), audit table) behind the same decide/get/audit protocol as the extracted MemoryDecisionStreamStore; registry takes `store=`, CLI takes `--decision-store`.
- Repaired AC-2: `run_envelope` now appends decision-stream op echoes under `## Decision stream` (envelopes without stream ops render byte-identically).
- Added 8 tests (cross-root one-outcome, restart replay, cross-root invalidation, rollback degenerate path, memory-default pin, corrective delivery, digest shape, two real CLI subprocesses sharing one store) + inventory note `2828-decision-stream-durability.md` (+8); appended this round's evidence to REPAIR-2828-NOTES.md.

## What worked
- The store-backed registry killed the contradiction: two real `python -m maistro.fleet_comms --decision-store` subprocesses share one outcome — second decision echoes "already decided" with the first outcome; corrective fetch across processes carries the reason verbatim.
- Distinguishing assertions proven: under the old discard behavior `## Decision stream`/`retry differently` are absent; without the shared store both processes print "recorded" (contradiction reproduced) — the new tests fail against the regressions they name.
- Gates at final head 6031a4cb9d: ruff check/format PASS (7962 files); fleet_comms 90 passed; suite inventory 20862 ok, all 21 suites ok; diff coverage vs merge base d1564fe1e2 ok (90% lines / 80% arcs per file); exact-debt-ledger 3/3 PASS; mypy maestro-core clean except the pre-existing maistro_bootstrap import-not-found env artifact.
- Vulture discipline held without ledger edits: the sqlite3.Row `row_factory` shortcut minted a new identity; replaced with the codebase's canonical `cursor.description` column-dict pattern (as metering.py:511/sqlite_learnings.py:498 document).

## What didn't
- AC-5 (keyboard/screen-reader worksurface deciding) remains UNVERIFIED: no worksurface composes this stream, and no owner walkthrough exists — cannot be closed from this lane.
- AC-6 (extends #1049, no second inbox) remains NOT PROVEN as a Workspace integration: `backend/routes/attention.py` still projects `services.attention`, not the fleet stream; hive-conductor has zero FleetComms references.
- The module-level global registry stays process-local by design (pinned by test); cross-process sharing requires opting into a store — no Workspace/HITL route reads the store yet.

## What might work next
- Project the decision stream into the Workspace inbox: have `services.attention`/HITL routes read the same durable rows (extend, do not fork, the #1049 authority), then prove two surfaces — chat and a worksurface route — deciding one row.
- Add a keyboard/screen-reader worksurface scenario against that row (existing hive frontend a11y suite patterns) and obtain the owner walkthrough the issue demands.
- Consider wiring `services.attention` consumers to `FleetComms` or the store so the "no second inbox" criterion is provable at the Workspace boundary, not only inside FleetComms.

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
