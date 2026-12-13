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
