---
inventory-delta:
  tests/: +19
---
# 2724-a10-production-vectors

Issue #2724 ([M3][A10]) is epic #2703's exit gate: it certifies the shipped
external-interaction production path that slices A1-A9 land and adds no feature
scope of its own (`docs/planning/epic-2703-slices.md`, slice 7). Its definition of
done asks for "executable negative and positive tests". Every prior round on this
lane had the negative *evidence* and none of the *nodes*: the shipped-composition
runs that produced the blocker (wrong identity, replay, store loss) were
heredocs and a `probe-production.py` living in a job directory, so each round
re-derived them by hand and the next round could not re-run them.

Changes:

- `tests/test_external_interaction_production_vectors_2724.py` (new, 19 node IDs):
  the vectors, executed against the shipped `maistro_server.main.app` object — the
  deployment's own router, middleware stack and OpenAPI surface — through
  `httpx.ASGITransport`, with the gateway wired the way
  `maistro_server/main.py` wires it at startup. Nothing is patched, no dependency
  override, no test-built app, no second store.
- No product code, no script, no ledger, no grant, no workflow and no other test
  changed. `docs/testing/issue-2724-certification-evidence.json` keeps
  `exit_ready: false`: this store is the in-memory reference implementation, which
  that file's own harness lists in `FORBIDDEN_EVIDENCE_CLASSES`, so passing here is
  refusal-semantics evidence, not a production lifecycle.

The node names are the contract, not prose.
`scripts/external_interaction_certification.py::REQUIRED_COVERAGE` names the vectors
a closure claim must put a test node behind, and `_covers_problems` rejects a claim
whose cited node does not exist — so the tests are named `test_replay_*`,
`test_revoked_link_*`, `test_forwarded_link_*`, `test_wrong_identity_*`,
`test_scanner_get_*`, `test_payload_change_*`, `test_malicious_input_*`,
`test_cross_tenant_*`, `test_no_account_required_*`,
`test_internal_hitl_regression_*`, `test_canonical_authority_*`, and one meta-test
(`test_vector_table_matches_the_harness_vocabulary`) fails if a declared vector ever
loses its node or if a vector ends up with neither a node nor a recorded blocker.

Coverage moved, deliberately left uncovered, and why:

- Covered now (11 vectors): AC1 `no_account_required`, `replay`, `revoked_link`,
  `forwarded_link`; AC2 `cross_tenant`, `payload_change`, `wrong_identity`,
  `scanner_get`, `malicious_input`; AC3 `internal_hitl_regression` (structural
  boundary half only); DOD `canonical_authority`.
- Left uncovered and recorded in `BLOCKED_VECTORS` with the owning slice, because a
  passing test would assert that a gap is correct: AC1 `independent_branch_progress`
  (A8 #2721 graph continuation), `restart` and `race` (durable invite store,
  multi-replica proof), AC2 `weak_factor` (A3 #2712 assurance + A2 #2706 verified
  principals) and `cancellation` (A8 #2721), AC4 `ci_evidence`/`uat_evidence`
  (hosted CI/UAT, unreachable from an isolated worktree), DOD
  `merged_production_path` (A2/A5/A9 still open upstream).
- `test_refusals_are_conditional_and_not_a_blanket_failure` is the anti-vacuity
  control for the above: a door that answered 404 to everything would pass every
  negative vector by accident, so the same token, client and route must answer 200
  and 201 when only the secret is right.

Notable shipped behavior these nodes pinned on first run (all fail-closed, none of
it asserted anywhere else at the composition level): the server's error handler
rewrites `HTTPException` into the uniform
`{"error": {"type": "http_error", "message": ..., "request_id": ...}}` envelope, so a
revoked, expired, forwarded and forged token are byte-identical apart from the
request id; a scanner `GET` with no identity header is `400` and a `POST` with no CSRF
header is `403` before the gateway is ever consulted; a `SettleRequest` body cannot
carry `interaction_id` (`extra="forbid"` -> `422`), so the settlement always names the
invite's own interaction; and with no gateway configured both external routes answer
`503` rather than revealing anything.

Reproduce:

```bash
uv run pytest tests/test_external_interaction_production_vectors_2724.py -q   # 19 passed
uv run python scripts/check-suite-inventory.py --suite tests/                 # PASS
uv run python scripts/check-external-interaction-certification.py --json      # BLOCKED, honest
```
