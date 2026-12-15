# Issue #2724: focused repair validation at 28a700f18f

## Frozen scope

Only issue #2724, assigned branch `auto-2724-2724-certify-external-interaction-production`, starting SHA `28a700f18f766c6eeb41eb24143728a39f7eed6f`, base `2d35c37280b87e0def8cc9729770f84c404cebfb`. Inspect existing architecture, tests and certification evidence; execute the requested exact vulture gate before considering any repair. No GitHub mutations or ledger changes without actual evidence.

Initial tree clean; prior work preserved. Prior attempts produced durable documentation commits but could not supply deployed provider UAT/hosted CI. This round will not invent that evidence or repeat a speculative ledger repair. Job snapshot contains no `check-*.log`; driver verification is unavailable. Writer role assumed from explicit repair assignment.

## Results

Requested CI-exact vulture command (`uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) passed: 1195 reviewed identities, 1195 findings, zero unclassified, base `2d35c37280b8`, candidate `28a700f18f76`. No scanner repair or ledger amendment is justified. Fresh `uv run ruff check .` and `uv run ruff format --check .` pass (8160 files); `uv run python scripts/check-suite-inventory.py` passes all 21 suites. `uv run python scripts/check-external-interaction-certification.py --json` exits 0, ADMISSIBLE landed=9/9, not certified. Strict `--gate` exits 1: `#2724 ADMISSIBLE at 28a700f18f766c6eeb41eb24143728a39f7eed6f: landed=9/9 missing=none`. The ledger still has `exit_ready=false`, `candidate_sha=null`, `claims={}`; no closure claim is authorized. `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: 188 passed, 1 xfailed (37.39s). The xfail is not accepted as production restart evidence. Previous claims are not fresh execution evidence.

Additional executed checks:
- `uv run pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q`: 39 passed.
- `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`: 169 passed, 5381 deselected.
- `uv run python scripts/check-doc-links.py`: 4145 markdown files, zero broken links.
- `git diff --check`: exit 0.

Read accepted ADR-081226-69ee and proposed ADR-120826-b7f4 (not an accepted override), canonical settlement implementation and shipped OIDC door test boundary. The continuation delegates to `settle_interaction` / `DurableRunStore.submit_hitl_answer`; no competing authority is introduced. The provider fixture is an in-process RSA/JWKS issuer, not deployed Entra or Google.

## Acceptance disposition

| Criterion | Fresh evidence and limits |
| --- | --- |
| AC1 no account, independent branches, restart/replay/race, revoked/forwarded links | Vector pack passed with one reference-store xfail; real-PG and whole deployed lifecycle **UNVERIFIED this round**. Prior PG results are historical only. |
| AC2 tenant/factor/payload/identity/scanner/malicious input/cancellation | Local vector pack passed; deployed provider and real-PG negative lifecycle **UNVERIFIED this round**. |
| AC3 internal HITL regression | 39 core pins and 169 hive tests passed at the exact starting SHA. |
| AC4 exact SHA and CI/UAT | Starting SHA published above. Captured dispatch contains no status/check source pinned to it; newest issue comments report the previous blocker, not new certification. Hosted CI and deployed email → Entra AND Google → scoped UI → policy-required exact-effect signing UAT **UNVERIFIED**. |
| DoD merged production path | **UNVERIFIED**; strict gate exits 1 and no certification claim is made. Canonical execution model unchanged. |

## Disposition

**BLOCKED**, not a production repair or merge approval. No actual vulture failure exists, so no quality ledger change is warranted. Owner must supply reachable candidate-pinned hosted CI and deployed positive/negative UAT for both providers. At that candidate execute fail-loud real-PG legs and complete AC-by-AC certification. Repeating local PG alone cannot establish the missing hosted/deployed evidence; this bounded round intentionally does not re-run it or inherit it as proof.

Changed only this validation note and `ATTEMPT-RETRO.md`; no tests added, inventory unchanged (21 suites), no inventory-delta note required. No GitHub mutations. Checked 1; certified 0; skipped 0; unexpected errors 0; external certification blocked.
