---
inventory-delta:
  packages/hive-conductor/backend/tests: +68
---
# 2829-evidence-gated-pack-search

Issue #2829 (M3-E) replaces Evolve's Elo-tournament search with an
evidence-gated pack search and adds its regression suite. The +68 splits as
the two new pack-search files (27 tests), the new approval-route file (6),
store/attention/service/graph additions below, plus 1 service-seam regression
test appended to an existing new file. No existing test was removed or
weakened; the tournament charter/recovery/replay suites are unchanged and
continue to prove the quarantined search.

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
- `tests/test_evolution_pack_search.py` (33 tests): the same domain on the
  canonical Run spine — one cycle is one canonical Run with
  propose/evaluate/promote NodeRuns, publications land on the shared
  exactly-once key, the publication fence's loser adopts the winner's payload
  and an incompatible Run id fails closed, a prior process's published
  evaluation is adopted without re-charging the harness, an evaluate index
  past the proposals is refused, the pack resolver fails closed on unknown or
  unsupported graph nodes, the journal head reports zero without a store,
  recovery dispatches a pack Run to the pack resolver rebuilt from durable
  provenance and fails closed without a restored domain, a claim without a
  matching eval hash is refused, an exhausted budget stops evaluation with a
  truthful reason, restart + replay yield the identical domain state (SQLite
  store), the service's pack restore path rebuilds the exact domain and the
  retired tournament view, a broken store or an unreplayable journal blocks
  restore with a truthful reason, `EVOLVE_SEARCH_MODE=pack` dispatches the
  cadence end to end, missing seed materialization refuses honestly, the
  preferred-approval Attention item and decision complete the promotion, the
  service approval seam publishes durably and loses the cross-process race
  correctly, env-derived cycle config parses with truthful fallbacks, a
  failed canonical Run is recorded verbatim, and the search mode defaults to
  the quarantined tournament with unknown values failing closed.
- `tests/test_evolution_pack_promotion_routes.py` (6 tests): the approve and
  reject endpoints record the attributed decision, refuse an anonymous click
  (403), map service unavailability to 503, an unknown request to 404 and an
  already-final decision to 409.
- `tests/test_evolve_domain_store.py` (+5): pack publications share the
  exactly-once fence, ordered replay and the effect-kind guard on every
  backend (memory/sqlite, plus the PostgreSQL leg), and pack snapshot kinds
  restore by kind while the tournament boundary query excludes them.
- `tests/test_attention_projection.py` (+3): a pending preferred promotion is
  a proactive Waiting item naming trial, benchmark and both decision hrefs;
  an approval without an id contributes nothing; an unavailable Evolve
  service contributes no items.

One conformance update inside an existing startup-wiring test: the
`_BrokenStore` doubles' `latest_snapshot` signatures gained the
`exclude_kinds` keyword the `EvolveDomainStore` protocol now carries (pack
boundaries must never be mistaken for tournament boundaries), so their
deliberate `RuntimeError("disk on fire")` is again the error the tests
observe — before the conformance fix the store call raised `TypeError` on the
unexpected keyword and the public failure text drifted.
