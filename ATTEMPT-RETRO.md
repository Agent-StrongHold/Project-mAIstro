## What I tried
- Frozen scope: #2724 only; assigned HEAD `3038d3726abf7312c50e1f3a545265971f82d0a1`, base `330ca84812cf0ec04d6b28044772de45d4030ffd`. Starting tree clean; preserved all prior commits.
- Read repository instructions, accepted ADR-081226-69ee and Proposed ADR-120826-b7f4, canonical settlement adapter, startup composition and adjacent tests.
- Inspected supplied dispatch and prior result.json; no driver check-*.log supplied. Newest six of 739 captured comments through 2026-12-15T07:01:54Z are lane markers/retros, not new owner artifacts.
- Tested the explicit vulture-repair hypothesis before any ledger edit; ran uv-managed exact-debt, certification JSON/strict, ruff check/format, interactions/composition, certification/adversarial vectors, hive HITL, suite inventory and doc-links gates.
- Updated existing docs/testing/issue-2724-current-attempt.md and this retrospective only. No tests/source/quality ledgers changed; no inventory delta required.
## What worked
- Vulture exit 0: 1195 reviewed identities -> 1195 findings, unclassified=0. No actual dead-identity repair or ledger amendment justified.
- Certification preflight exit 0: ADMISSIBLE, 9/9 landed, certified=False at exact assigned HEAD. Strict refusal preserves honest certification boundary.
- Fresh tests: 111 interactions passed / 21 skipped; 188 certification+vector tests passed / 1 xfailed; 169 hive HITL tests passed. All three pytest commands exit 0.
- Ruff check/format exit 0; suite inventory matches 21 suites; doc links exit 0. Worker-generated check logs are in job 82b8869eb98b4a71a5e291ebe43ab054.
- Existing production forwarding uses settle_interaction and the Container graph_run_store, consistent with canonical Goal -> Graph -> Run -> NodeRun -> Attempt.
## What didn't
- Strict certification exits 1: "#2724 ADMISSIBLE at 3038d3726abf7312c50e1f3a545265971f82d0a1: landed=9/9 missing=none". Ledger exit_ready=false, candidate_sha=null, claims={}.
- AC4 remains UNVERIFIED: no candidate-pinned hosted CI or deployed email -> Entra AND Google -> scoped UI -> policy-required exact-effect signing UAT was executed or newly supplied. Lane may not push or manufacture evidence.
- Full AC1/AC2 production certification and DoD remain UNVERIFIED. This round skipped 21 PG-gated tests; prior-SHA PG results were not reused as current-candidate proof. The vector xfail documents the in-memory reference reconstruction limitation, not a passing lifecycle test.
- Prior attempts repeatedly validated local gates without obtaining external owner evidence; more speculative code/ledger edits would not solve that blocker.
## What might work next
- Owner supplies hosted CI and deployed positive/negative lifecycle UAT for both providers at an exact reachable candidate SHA; do not redispatch a ledger-repair lane without actual failing scan evidence.
- At that candidate, execute real-PG legs with MAISTRO_REQUIRE_PG_LEGS=1 and rerun strict certification, publishing AC-by-AC evidence without weakening the gate.
- Checked 1; certified 0; skipped issues 0; unexpected errors 0; BLOCKED on external certification evidence.
