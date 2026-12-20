## What I tried
- Froze scope to issue #2864 at f6b8b0e2dade in the assigned worktree; read supplied dispatch evidence and all five check logs.
- Read ADR-032, accepted Workshop protocols ADR-121326-2861, and proposed commercial ownership ADR-120826-2711 (not treated as accepted authority).
- Resolved committed merge fragments in uv.lock, .github/workflows/quality.yml and docs/testing/inventory/baseline.json; retained upstream compaction and commerce inventory registration.
- Updated the existing commerce inventory note without changing its +128 delta; recorded acceptance evidence in REPAIR-2864.md.
- Ran uv lock --check, uv sync --locked --extra dev, exact vulture command, provenance policy, shipped-surface truth, radon, lifecycle and baseline-provenance gates, ruff check/format, commerce pytest, workflow regression pytest and commerce inventory check.

## What worked
- uv lock --check resolved 467 packages; locked dev sync checked 217 packages. Lock TOML, workflow YAML and inventory JSON parse successfully with no conflict markers.
- Exact requested vulture command passed: 1251 findings, zero unclassified identities; no ledger amendment necessary. Its companion provenance-policy and shipped-surface checks passed.
- uv run ruff check . and uv run ruff format --check . passed (5107 files); git diff --check passed.
- uv run pytest packages/commerce/tests -x -q: 128 passed; suite inventory: 128 unique identities and no copied evidence.
- Radon measured 122 blocks matching 122 ledger entries. Correcting the workflow ceiling to 122 made all five tests/test_complexity_gate_scope.py tests pass.

## What didn't
- All supplied checks initially failed: "error: Failed to parse `uv.lock`"; committed conflict markers caused "missing comma between array elements, expected `,`".
- Provisional conflict arithmetic failed the existing regression: "XENON_BASELINE (124) diverges from the radon ledger's length (122)"; fixed using measured evidence, not a ceiling increase.
- Lifecycle gate still fails: "commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization". Candidate self-authorization is forbidden.
- Provenance verification still fails: "quality/reachability-baseline.json: derivation inputs changed since the capture (scripts/check-reachability.py)". Non-vulture policy ledger edits are outside this repair authorization.
- No actual finalized BookMaker export or live sandbox order was exercised. Generated PDFs/stubbed HTTP prove only local composition reachability.
- Widget action metadata is not server-side reauthorization evidence; no commerce integration was found in core/hive production host code.

## What might work next
- Authorized owner lands the OrderStatus classification/grant on trusted base, then reruns the unchanged lifecycle gate.
- Assign provenance-ledger ownership; recapture through the established provenance generator and verify, without hand-editing digest pins.
- Supply an actual finalized BookMaker artifact and sandbox credentials for the shell DoD; record the sandbox order receipt without secrets.
- Complete commerce widgets through the accepted core manifest/registry and existing governed-action path; prove server-side authorization with denied-action tests.
- Rerun required CI on the final candidate; this commit is a partial repair handoff, not integration approval.
