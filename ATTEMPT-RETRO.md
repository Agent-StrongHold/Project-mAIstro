## What I tried
- Frozen scope: issue #2724 only; assigned branch/worktree at cf1cf20b03a3dbf4d75efb3de13b2f516e48f22f, base f53fbc96120bac2d48bd7fb911d827c3279106ee. No GitHub mutation or ref refresh.
- Initial `git log --oneline -20`, `git diff --stat`, `git status --short`: existing repairs committed, worktree clean; no incoming changes to salvage.
- Read previous retrospective: repeated local verification cannot supply missing deployed/provider certification. Will validate the exact requested gate and acceptance evidence, not start another speculative repair.
- Job directory listing: no check-*.log files supplied.
- Read repository instructions, docs authority hierarchy, Accepted ADR-077 and ADR-090726-9a4e; Proposed ADR-120826-b7f4 is context, not overriding authority. ID-token identity verification is not a replacement for opaque sessions or exact-payload signing.
- Inspected startup verifier composition (main.py:722-740,858-868), canonical settlement adapter, gateway ordering and real-OIDC test. Test constructs a FastAPI router app and reconstructs pools, not a deployed email/browser/signing/full-process lifecycle.
- Appended fresh commands, results, AC-by-AC evidence limits and owner handoff to docs/testing/issue-2724-validation-a359246bab.md; changed only that report and this retrospective. No speculative implementation or ledger repair.

## What worked
- Existing commits include OIDC production composition and signed-claim integrity fixes; preserving them.
- CI-exact vulture command completed exit 0 at cf1cf20b03a3: 1196 reviewed identities -> 1196 findings; unclassified=0. No ledger repair warranted (/tmp/2724-c119-vulture.log).
- Root Ruff lint and format checks pass (8031 files). Strict certification reports ADMISSIBLE, landed=9/9, certified=False and exits 1; this is not a new scanner defect.
- Created issue-specific PG18 container maistro-2724-c119ea40-pg (loopback port 55543); real Alembic empty-to-077 migration passed. No existing container touched.
- Fresh fail-loud PG/OIDC/HTTP pack: 136 passed, 0 skipped; canonical durable-runs/server API/certification/vector regression: 1984 passed, 93 skipped, 5 xfailed (PG legs separately executed). Internal HITL door + invitation lifecycle + assurance policy: 137 passed. Logs /tmp/2724-c119-{pg-pack,regression,hitl-assurance}.log.
- Default certification preflight exits 0 (ADMISSIBLE 9/9); suite inventory passes all 21 suites / 41268 unique IDs / zero duplicate evidence. No tests changed; no delta note required. Stopped only this round's PG container, preserving data.
- Frozen dispatch issue body requires deployed email/provider/scoped UI/signing lifecycle, real PG, internal HITL regression, exact SHA + CI/UAT evidence. Prior result independently confirms remaining certification limits; not treating prior test counts as fresh evidence.

## What didn't
- Driver check logs absent: job directory has dispatch-context-receipt.json, dispatch-context.json, events.jsonl, manifest.json, prompt.txt, state.json only.
- `uv run python scripts/check-external-interaction-certification.py --gate` exits 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Surface discovery is not whole-path certification. No local failing implementation test has been found to repair; hosted CI and deployed email/provider/UI/signing/process-restart acceptance remain UNVERIFIED.

## What might work next
- Owner must execute hosted CI and whole-path deployed/provider-test-environment certification at pinned candidate cf1cf20b03a3dbf4d75efb3de13b2f516e48f22f (or rerun at a new candidate): email, both provider flows, scoped UI, policy-required exact-payload signing, full-process restart, real-PG continuation and adversarial vectors.
- Preserve exit_ready:false, candidate_sha:null and empty claims until supported. Do not dispatch another no-op scanner/ledger repair: exact Vulture is green and local tests cannot substitute for the absent whole-path environment.
- Outcome BLOCKED. checked=1 issue; done=1 local validation; skipped=0 issues; errors=0 unexpected failures; next=owner-provided CI/UAT evidence.
