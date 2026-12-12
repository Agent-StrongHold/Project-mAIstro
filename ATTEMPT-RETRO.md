# ATTEMPT-RETRO — issue #2724 verifier round at head `d2c225dd3e` (job `db05012fd3d44f0f82ab39aa41a22167`)

## What I tried
- Froze scope to #2724 at head `d2c225dd3e`; verified supplied base `b51b303cfa` still equals `origin/develop` after a read-only fetch (`git fetch origin develop`) — no drift, so the develop-sync block from the prior round is already resolved by merge `9cb219c44b` and no conflict resolution was needed.
- Scanned the supplied dispatch context (79 sources, 1552 issue comments) for new owner-supplied hosted-CI/UAT artifacts: only lane progress/retro bot markers and nine unrelated Codex review summaries. No new evidence exists.
- Confirmed the job directory has no driver `check-*.log` (`checks: []`) — 16th consecutive round; driver verification remains UNVERIFIED, battery remains lane-executed.
- Confirmed the delta from battery SHA `9cb219c44b` (whose green full battery is recorded in `docs/testing/issue-2724-current-attempt.md` and job `752c04cb`'s `worker-*.log`) is docs-only: `git diff --stat 9cb219c44b d2c225dd3e` = ATTEMPT-RETRO.md + issue-2724-current-attempt.md. Per standing consensus, did NOT redispatch the identical full-battery rerun.
- Ran fresh focused instruments at `d2c225dd3e` (all `uv run`): `ruff check .` exit 0; `ruff format --check .` exit 0 (8055 files); `python scripts/check-external-interaction-certification.py --json` exit 0 (ADMISSIBLE, landed 9/9, absent 0, certified=false, AC1–AC4+DOD rows EXECUTABLE); same script `--gate` exit 1 (expected fail-closed while `exit_ready:false`); `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q -rx` → 188 passed, 1 xfailed (documented strict xfail, in-memory reference reconstruction); `python scripts/check-suite-inventory.py` exit 0 (21 suites match).
- Prepended this round to `docs/testing/issue-2724-current-attempt.md`; no source, test, or quality-ledger edits; no GitHub mutation.

## What worked
- All deterministic instruments reproduce the recorded fail-closed contract at this head: report exit 0 `ADMISSIBLE {absent:0, landed:9, partial:0}`, gate exit 1, 188+1x vectors, inventory 21 suites — byte-identical outcomes to the `9cb219c44b` battery round on the same source tree.
- Ledger state is honest and unchanged: `exit_ready:false`, `candidate_sha:null`, `claims:{}`; nothing is claimed, so the CI step passes by design.
- Carry-over reasoning is sound and documented: docs-only delta means the recorded green battery (147 core + 50 server real-PG, 90 HITL, zero skips) applies to this tree without a rerun.

## What didn't
- No owner artifacts arrived: AC4 (hosted CI at an exact candidate SHA and full email/Entra/Google/UI/required-signing UAT for both providers) remains unproducible from a lane that cannot push and has no deployed provider test bed. This is the sole blocker; it is not locally repairable.
- The dispatch supplied no `check-*.log` files, so nothing new could be verified from the driver side either.

## What might work next
- Release owner: run hosted CI and complete deployed UAT (email delivery, Entra AND Google verification, scoped UI, policy-required signing) at an exact candidate SHA; then populate `docs/testing/issue-2724-certification-evidence.json` (set `exit_ready`, `candidate_sha`, claims) and require `scripts/check-external-interaction-certification.py --gate` exit 0.
- Do not redispatch identical local reruns without new artifacts or a concrete failing command; preserve canonical settlement forwarding and the stronger approval refusal; never equate OIDC `amr=mfa` with a signature over the exact effect.
