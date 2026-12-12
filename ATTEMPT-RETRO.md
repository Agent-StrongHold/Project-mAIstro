## What I tried
- Snapshot: issue #2724 only; assigned worktree/branch; starting/tested SHA `ea95c8c07aa9e4c6511829ce9659ecac86f2fc01`, base `e8bc35e646792a9c08fab26174e183dde726ad2d`. No remote mutations or repeated live enumeration.
- `git log --oneline -20`, `git diff --stat`, `git status --short`: existing implementation committed, clean initial tree; no uncommitted salvage needed. Base already an ancestor (exit 0); no merge needed.
- Read supplied dispatch, prior result/retro, certification ledger/gate, shipped OIDC/HTTP/canonical-settlement implementation and adjacent tests. Read Accepted ADR-081226-9944, ADR-082826-b601, ADR-083026-6c72; ADR-120826-b7f4 is Proposed. Preserve the canonical spine and existing forwarding; no new authority.
- Changed only `docs/testing/issue-2724-current-attempt.md` (new focused assessment) and this retro. No speculative product/test/ledger/grant changes; no test inventory delta needed.
- Ran exact vulture gate; full-tree ruff check/format; suite inventory; certification preflight/strict gate/vector tests; real-PG core and shipped HTTP/OIDC anchors; internal HITL/invitation anchors. Exact commands and AC-by-AC limits in the assessment.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed identities = 1196 findings, unclassified=0. Log `/tmp/2724-fe241628-vulture.log`. No ledger amendment justified.
- Ruff check and format pass (8035 formatted); inventory 21/21; certification preflight 9/9 surfaces, ADMISSIBLE. Certification/vector tests: 188 passed, 1 xfailed.
- Isolated PG18 `maistro-2724-fe241628-pg`, DB `cert2724`: migrated empty DB -> 077 after TCP readiness. `MAISTRO_REQUIRE_PG_LEGS=1` + both test DSNs: core PG pack 31 passed; server OIDC/HTTP continuation/composition pack 15 passed; 0 skipped. Container stopped with data retained; shared services untouched.
- Internal HITL/invitation pack: 107 passed. Worker logs under supplied job `fe24162875b242f9872ad2819be34f27/worker-*.log`; these are independent evidence, not driver logs.
- Historical cited `a4641f06211b470f9a4c360004bd6e03/check-1.log` reads `C901 lifespan is too complex (12 > 10)` at hive-conductor/backend/main.py:213; current full-tree ruff passes, so that historical failure is not reproduced.
- Honest certification ledger untouched: `exit_ready: false`, `candidate_sha: null`, `claims: {}`. Prior work preserved without adding another guessed repair.

## What didn't
- Supplied current driver evidence: `check-*.log` not found; skipped. No driver pass inferred.
- Initial isolated-PG migration: `connection to server at "127.0.0.1", port 55546 failed: server closed the connection unexpectedly`. Docker logs confirm Unix-socket readiness observed the temporary bootstrap server before TCP startup. Reused the same retained container with host TCP `SELECT 1` readiness; migration/tests then pass. This was validation setup, not a product failure.
- `uv run python scripts/check-external-interaction-certification.py --gate`: exit 1; `ADMISSIBLE` not `CERTIFIED`. Hosted CI and whole-path Entra/Google email/browser/signing UAT at the tested candidate are UNVERIFIED. Generic local issuer and pool reconstruction do not establish provider certification or process restart.
- Supplied #2751 is draft/open/unmerged at `fc8b692a57433c34296d4b37be81f0875d85a360`, not this tested SHA. Prior local-only attempts stalled on this same evidence class; more unchanged local suites cannot supply it.

## What might work next
- Authorized owner: pin a candidate, obtain hosted CI at that exact SHA and execute/publish whole-path evidence for delivered email, Entra AND Google, scoped UI, policy-required exact-payload signing, process restart/replay/race/revoked-forwarded links, cancellation, and canonical Run continuation.
- Repair actual failures from that evidence; do not amend the fail-closed certification ledger or invent vulture findings to make a local-only round look complete.
- Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0 unresolved validation defects (one recovered PG setup race); next=owner-side CI/UAT evidence. Commit docs/retro locally; no push or integration approval.
