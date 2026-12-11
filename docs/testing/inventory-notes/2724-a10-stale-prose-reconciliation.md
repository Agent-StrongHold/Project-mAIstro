---
inventory-delta:
  tests/: +0
  packages/maistro-core/tests: +0
---
# #2724 — stale prose reconciled with the landed canonical settlement continuation

No test nodes are added, removed, renamed or re-parametrized in this round.
The delta is **zero** for every suite; this note records that explicitly
because the round edits one test file
(`tests/test_external_interaction_production_vectors_2724.py`) and one of
its contract tests asserts on the edited data.

What changed:

- `BLOCKED_VECTORS` reasons in
  `tests/test_external_interaction_production_vectors_2724.py` were
  reconciled with head `6ecaf21140`: the three entries that premised "the
  gateway records a settlement without answering or resuming a waiting
  NodeRun" / "this HTTP door still does not settle a canonical NodeRun" /
  "external settlement does not reach the canonical NodeRun continuation"
  were rewritten. The composition gap they described is closed
  (`ExternalCanonicalSettlement` forwarded before `record_settlement`,
  composed in both branches of `_compose_interaction_gateway`); the entries
  now block on the genuinely remaining evidence gaps (no HTTP → real-PG E2E
  node in this pack; gap (1), A2's uncomposed OIDC producer). No vector key
  was added or removed, `test_vector_table_matches_the_harness_vocabulary`
  and `test_blocked_vectors_name_an_owning_slice_or_environment` still pass
  unchanged.
- `docs/testing/issue-2724-certification-evidence.json` AC1/AC2/DOD notes
  and `docs/testing/issue-2724-current-attempt.md` (title + new round
  entry) were updated in place for the same reason. `exit_ready` stays
  `false`; `claims` stays empty.

Suite inventory re-checked after the edits:
`uv run python scripts/check-suite-inventory.py --suite tests/` → `ok`
(`packages/maistro-core/tests` and `packages/maistro-server/tests` were
re-checked green by the verify driver at `6ecaf21140` and their counts are
untouched by prose-only edits).
