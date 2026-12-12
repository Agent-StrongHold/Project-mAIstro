---
inventory-delta:
  packages/hive-conductor/backend/tests: +28
---
# 2829-evidence-gated-pack-search

Issue #2829 (M3-E) replaces Evolve's Elo-tournament search with an
evidence-gated pack search and adds its regression suite. The +28 splits as
27 tests in two new files plus 1 service-seam regression test appended to an
existing new file; no existing test was removed or weakened.

- `tests/test_pack_search_domain.py` (17 tests): the domain in isolation —
  eval-hash determinism and content binding, propose-from-telemetry/eval-
  failure determinism, promotion refusals without evidence / without a
  matching eval hash / for an unmeasured benchmark, candidate promotions
  carrying the full evidence record, preferred promotions requiring a
  recorded human approval, finality of a recorded decision, budget-ledger
  bounding with a truthful refusal reason, the read-only retired population
  archive, exact export/restore round-trip, journal replay reconstructing the
  identical domain, replay refusing an unknown effect kind, replay idempotence
  for duplicate proposals, and unresolved-request accounting.
- `tests/test_evolution_pack_search.py` (11 tests): the same domain on the
  canonical Run spine — one cycle is one canonical Run with
  propose/evaluate/promote NodeRuns, publications land on the shared
  exactly-once key, a claim without a matching eval hash is refused, an
  exhausted budget stops evaluation with a truthful reason, restart + replay
  yield the identical domain state (SQLite store), the service's pack restore
  path rebuilds the exact domain, `EVOLVE_SEARCH_MODE=pack` dispatches the
  cadence end to end, missing seed materialization refuses honestly, the
  preferred-approval Attention item and decision complete the promotion, the
  service approval seam publishes durably and a recorded decision is final,
  and the search mode defaults to the quarantined tournament with unknown
  values failing closed.

The tournament charter/recovery/replay suites are unchanged; they continue to
prove the quarantined search. One conformance update inside an existing
startup-wiring test: the `_BrokenStore` doubles' `latest_snapshot` signatures
gained the `exclude_kinds` keyword the `EvolveDomainStore` protocol now
carries (pack boundaries must never be mistaken for tournament boundaries),
so their deliberate `RuntimeError("disk on fire")` is again the error the
tests observe — before the conformance fix the store call raised `TypeError`
on the unexpected keyword and the public failure text drifted.
