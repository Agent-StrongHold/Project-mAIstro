# Issue #2724 — focused repair at 7ab09f0815

## Frozen scope and initial evidence

- Only issue #2724, supplied dispatch snapshot, assigned worktree and starting SHA `7ab09f0815a094a5c0231e37bc5e8906ff98f706`; no GitHub mutations or refreshed enumeration.
- Initial `git log --oneline -20`, `git diff --stat`, and `git status --short`: prior work committed; no uncommitted salvage required.
- Supplied job directory has no `check-*.log` files. Driver verification cannot be inspected.
- Prior attempts repeatedly blocked on external hosted CI/deployed provider evidence. This round will execute focused validation, not manufacture evidence or repeat wholesale provenance changes.
- Assumption: writer role applies (explicit assigned repair and commit requirement). No implementation change unless an executed check demonstrates a defect.

## Results

- CI-exact vulture command: exit 0, 1195 reviewed identities / 1195 findings; no ledger repair warranted.
- Certification preflight: ADMISSIBLE, 9/9 surfaces, certified=False. Strict `--gate`: exit 1 (certification not established).
- `uv run ruff check .`: pass. `uv run ruff format --check .`: 8167 files already formatted.
- `uv run pytest tests/test_external_interaction_production_vectors_2724.py tests/test_external_interaction_certification.py -x -q`: 188 passed, 1 xfailed (27.07s). This is not deployed provider or real-PG certification.
- Assigned base resolves and `git merge-base --is-ancestor 0857318467063b6aff2433620cc0b0e6d7afc84a HEAD` exits 0.
- `uv run pytest packages/maistro-core/tests/graph packages/maistro-core/tests/interactions packages/maistro-server/tests/api -x -q`: 3671 passed, 190 skipped, 4 xfailed (147.89s).
- `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`: 169 passed, 5397 deselected (15.61s).

## Architecture and external evidence

Read Accepted ADR-081426-1f7c (mechanics only), ADR-082826-d9f5 (canonical Run store), ADR-090726-9a4e (exact-payload approval evidence), and Proposed ADR-120826-b7f4 (not overriding accepted authority). No code or authority changed. Inspected shipped composition at `packages/maistro-server/src/maistro_server/main.py:132-145`: PG invite store receives the canonical settlement adapter; no database uses the explicitly process-local reference implementation. Composition preflight is not proof of deployment or policy-required signing.

The supplied capture is dated 2026-12-20, not the previous round's capture. Issue metadata now labels this program `deferred:v1.2` (description: owner-deferred; redesign required). This is evidence only, not authorization to redesign within this lane. PR #2751 remains draft, `mergeable_state=dirty`, head `00bb5399dd54d23af05204bf6d7743586aa61087`, not this candidate. The three new comments since the previous capture are the previous lane's start/block/retrospective, not hosted CI or deployed UAT evidence. No new candidate-pinned certification artifact established.

## Acceptance disposition

| Criterion | Fresh evidence / explicit limit |
| --- | --- |
| AC1 no account, branches, restart/replay/race, revoked/forwarded | Local vectors pass, but real-PG legs not re-executed this focused round and deployed lifecycle UNVERIFIED. Prior results are not adopted as current proof. |
| AC2 tenant/factor/payload/identity/scanner/malicious-input/cancellation | Local vectors pass; deployed Entra/Google plus policy-required signing and real-PG negative/positive lifecycle UNVERIFIED this round. |
| AC3 internal HITL | 3671 core/server and 169 hive tests passed; skips/xfails disclosed above. |
| AC4 exact SHA and CI/UAT | Exact tested SHA published above; hosted CI at that SHA and deployed email through both providers/scoped UI/signing UAT UNVERIFIED. |
| DoD merged production path | UNVERIFIED; strict certification gate exits 1. No integration/closure claim. |

## Disposition

BLOCKED. No demonstrated source or vulture defect to repair; no speculative ledger edits, test additions, or inventory delta. Unlike prior exhaustive loops, stop after confirming the external blocker instead of re-running the full real-PG/provenance battery. Owner must provide candidate-pinned hosted CI and deployed positive/negative lifecycle UAT for both providers, and clarify the deferred/redesign disposition before further implementation. Re-run real-PG legs with `MAISTRO_REQUIRE_PG_LEGS=1` when that evidence is available. Checked 1, done 0, skipped 0, unexpected errors 0; next: owner evidence.
