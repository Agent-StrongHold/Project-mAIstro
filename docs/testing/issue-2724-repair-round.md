# Issue #2724 bounded repair round

## Frozen scope

- Issue: #2724 only; branch `auto-2724-2724-certify-external-interaction-production`.
- Starting HEAD: `08299192e7bf2a3df2166fc0cfff786885eb3114`; supplied base: `b51b303cfaced2402ce528fe1c4ab2a3850e9c94`.
- Job evidence snapshot: `/home/dev/maistro/jobs/d73106ded92d4b758dfdec90082da3a0/dispatch-context.json` and directory contents inspected once; no `check-*.log` files supplied.
- Process only issue acceptance, existing certification implementation/tests, relevant ADRs, and the explicitly requested exact-debt vulture gate. Do not enumerate or fetch additional issues/PRs.
- Initial `git log --oneline -20`, `git diff --stat`, and `git status --short`: supplied HEAD resolves, tree clean, prior documentation and implementation preserved.
- Prior-attempt diagnosis: existing retrospective reports missing owner-side hosted CI/deployed UAT evidence, not an identified production defect. Avoid another unsupported implementation or identical full battery rerun.
- Assumption: this is the writer repair role (explicit lane assignment); verifier-only prohibition on edits does not apply. No remote mutations permitted.

## Validation and disposition

- Supplied issue body requires deployed email → Entra AND Google → scoped UI → policy-required signing → canonical response → real graph continuation, plus real PG and AC-by-AC exact-SHA CI/UAT evidence.
- Prior result inspected at `jobs/db05012fd3d44f0f82ab39aa41a22167/result.json`: verdict BLOCKED; no driver checks; existing source battery is historical evidence only, not re-executed evidence in this round.
- Scoped dispatch extraction for #2724 / supplied #2751 found 74 non-progress rows, all attempt retrospectives; no independent hosted-CI/deployed-UAT artifact was supplied. Extraction initially included unrelated snapshot rows; those were not pursued. Scoped summary saved in the job directory as `worker-dispatch-scoped-summary.json`.
- Current issue remains open; no certification claim made.
- Exact requested vulture command executed: `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 0, 1196 reviewed identities / 1196 findings, unclassified 0. No unbanked identity exists; no ledger amendment justified.
- `git merge-base HEAD b51b303cfaced2402ce528fe1c4ab2a3850e9c94` resolves to that supplied base; no unfinished sync/conflict. Delta from historical battery commit `9cb219c44bf547f1668aa0b6f33e035c9e09c705` to starting HEAD contains only two Markdown files. This verifies source identity, not historical test outcomes.
- Read accepted ADR-081426-1f7c, ADR-082826-d9f5, and ADR-090726-9a4e: mechanics must not own lifecycle; canonical RunStore owns Run/NodeRun/Attempt; exact-effect WebAuthn/Biscuit approval evidence cannot be replaced by OIDC MFA.
- Inspected `canonical_settlement.py`: re-derives the request from the durable pause and calls canonical `settle_interaction` before gateway audit; plain answer path refuses governed approvals. No competing authority is appropriate.
- Certification ledger inspected directly: `exit_ready:false`, `candidate_sha:null`, `claims:{}`. Historical notes explicitly leave URL token carriage and invite retention unresolved; these are residual risks, not silently certified behavior.
- Historical driver failure log inspected directly at `jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`: `C901 lifespan is too complex (12 > 10)` in Hive backend `main.py:213`. Fresh root lint passes, so that recorded failure does not reproduce. No new speculative repair is warranted.

### Executed validation at starting HEAD

All validation below ran with `uv run`, timeout 1800 seconds. No added/removed tests, hence no inventory delta is needed.

| Command (after `uv run`) | Outcome |
| --- | --- |
| `ruff check .` | exit 0, all checks passed |
| `ruff format --check .` | exit 0, 8056 files already formatted |
| Exact vulture command above | exit 0, 1196 = 1196, unclassified 0 |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0, ADMISSIBLE 9/9, certified=False |
| Same script `--gate` | **exit 1**, certified=False; preflight presence is not lifecycle certification |
| `pytest packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py -x -q` | 40 passed |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py -x -q` | 39 passed |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q -rx` | 188 passed, 1 xfailed (explicit in-memory reconstruction limitation, not durable restart proof) |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5391 deselected |
| `python scripts/check-suite-inventory.py` | exit 0, all 21 suites match, no duplicate evidence |

`git diff --check` also exits 0. An attempted note edit with a nonmatching search string was refused by the edit tool without changing the file; the corrected batched edit succeeded.

### Acceptance disposition

| Criterion | Fresh evidence and remaining limit |
| --- | --- |
| AC1: accountless, independent progress, restart/replay/race, revoked/forwarded links | Named shipped-router vectors pass. Composition and canonical forwarding tests pass. Real-PG/SIGKILL and deployed whole path are **UNVERIFIED this round**, not inferred from the reference-store xfail or old claims. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Named router vectors and real cryptographic OIDC verifier tests pass. Exact-effect policy-required signing, real-PG cancellation and deployed-provider negatives remain **UNVERIFIED this round**. |
| AC3: internal HITL | 90 selected backend regressions pass; external-door boundary vector passes. |
| AC4: exact SHA and CI/UAT | Local tested SHA is starting HEAD above. No current driver logs supplied. Hosted CI and deployed email/Entra AND Google/scoped UI/signing UAT remain **UNVERIFIED**. |
| DOD: merged certified production whole path; one authority | Canonical forwarding inspected/tested; no implementation or authority changes. Merged/deployed certification remains **UNVERIFIED**. |

**Disposition: BLOCKED**, not merge-ready. No code, tests, quality ledgers or grants changed. A release owner must supply exact-candidate hosted CI and deployed whole-path evidence for both providers; only then populate the existing certification ledger and require `--gate` exit 0. Do not redispatch another identical local battery without new evidence or a concrete new failing command.

Progress: checked=1 issue; done=1 bounded assessment; skipped=0 issues; errors=0 unexpected validation failures (strict certification gate exit 1 is the recorded blocker). Next: owner-side exact-candidate release evidence.
