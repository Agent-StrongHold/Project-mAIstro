---
inventory-delta:
  tests/: +14
---
# #2724: a closure-claim citation must name the vector it cites

Adds 14 nodes, all in this lane's own certification harness. No product module and
no existing assertion is removed or weakened.

`tests/test_external_interaction_certification.py` (+13):

- `TestCoverageNodeResolution::test_a_cited_node_must_name_the_vector_it_covers`
  (8 parameterized cases: accepted — a test name that states the vector, a plural
  spelling folded onto it, a docstring that states it, a class name that states it;
  refused — a sibling test naming a *different* vector in the same file, a name whose
  letters merely contain the slug (`test_embrace_the_door` for `race`), a module
  docstring that lists the vector, and a class docstring that does);
- `TestCoverageNodeResolution::test_one_passing_test_cannot_cover_the_whole_table`
  against the real tree, citing the harness's own CLI smoke test for all 18 vectors;
- `TestEndToEndAgainstAFabricatedProduct::test_a_vector_named_claim_certifies`,
  `test_one_node_stretched_over_every_vector_is_refused`,
  `test_expected_failure_node_is_refused_through_the_gate` and
  `test_a_claim_about_another_commit_is_refused_in_this_tree`: the same four ledger
  shapes driven through the wired `--gate` over a fabricated repository with real git
  history and real test files, with no stubbed evidence source;
- the fixture rename that made the two families above possible: `_complete_claims`
  cites one node per vector and the stub `read` returns `_vector_nodes(model)`
  instead of a single `def test_vector`, because a synthetic claim must satisfy the
  same citation rule as a real one.

`tests/test_external_interaction_production_vectors_2724.py` (+1):

- `TestDODCanonicalAuthority::test_covered_vector_nodes_survive_the_gate_citation_rule`
  runs the real `_covers_problems` against this file: every vector in
  `COVERED_VECTORS` has a node the gate accepts, and every vector in
  `BLOCKED_VECTORS` has none.

## Why

`_covers_problems` checked that a cited node exists at its Python scope and is not an
expected failure. It never checked that the node has anything to do with the vector.
Executed against this tree at `ee6b70a390`, a claim mapping all seven `AC1` vectors —
including `restart` and `race`, which the ledger records as unmet prerequisites — onto
the single node
`tests/test_external_interaction_certification.py::TestCli::test_report_mode_exits_zero_even_when_blocked`
returned **zero** problems. With an allowed evidence class and the candidate's own SHA
around it, that is the exact ledger `TestLedgerGateRuns::test_complete_claim_certifies_the_candidate`
was asserting certifies, so "cross-tenant, weak factor, payload change, wrong
identity, scanner GET, malicious inputs and cancellation tested" would read as proven
to CI while nothing of the kind was cited. That is the same class of hole the previous
round closed for xfail nodes (`745491130b`), one level up.

The rule is word-level, not substring-level: every token of the vector slug must
appear in the node's own name, one of its enclosing class names, or its docstring,
with camel-case split and plurals folded. Module text is excluded on purpose, because a
certification suite names every vector somewhere in its module docstring and table.

No claim is made and no state flips: `exit_ready` stays `false`, `claims` stay empty,
`quality/` is untouched, and `--gate` still exits 1 for the same upstream reasons.
