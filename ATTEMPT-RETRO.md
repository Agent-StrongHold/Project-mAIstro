## What I tried
- Froze scope to #2724, starting `96b1f350926e`, supplied base `b51b303cfaced`; read repository instructions, dispatch evidence, prior result and historical C901 log.
- Preserved inherited work in `../incoming-2724.patch` and `../incoming-2724-index.patch` before resolving `ATTEMPT-RETRO.md`.
- Finished the already-started exact-base merge as `9cb219c44bf547f1668aa0b6f33e035c9e09c705`; retained the incoming `docs/coordination/41-draft.md` unchanged.
- Read accepted runtime/store/Hybrid ADRs and proposed interaction ADR; inspected shipped PG/OIDC composition, canonical forwarding and test bodies.
- Ran `uv sync --locked --extra dev`, ruff check/format, CI-exact vulture, radon, route-permissions, promotion, reachability, direct-effects, enumerations, inventory and certification preflight/strict gate.
- Reused existing PG18 at migration 077; ran scoped core/server PG tests, certification vectors and backend HITL tests via `uv run pytest` with long timeouts.
- Updated `docs/testing/issue-2724-current-attempt.md` with exact commands, acceptance limits and job-local `worker-*.log` locations; no source/test/ledger changes.

## What worked
- Merge conflict resolved without discarding work; first durable artifact committed before further validation.
- Fresh ruff and exact-CI vulture pass: 1196 reviewed identities = 1196 findings, unclassified 0; no ledger amendment justified. All other listed static gates pass.
- At tested merge SHA: 147 core + 50 server passed with required PG legs and zero skips; server suite includes actual SIGKILL/restart and canonical Run completion.
- Certification/vector pack: 188 passed, 1 documented strict xfail (reference-store reconstruction, not counted as durable evidence); backend HITL: 90 passed.
- Normal-environment inventory: all 21 suites match; preflight ADMISSIBLE 9/9; strict gate honestly exits 1, not CERTIFIED.

## What didn't
- Initial status was `UU ATTEMPT-RETRO.md`: the prior merge was unfinished, not a new production defect.
- Manifest has `"checks": []`; no driver `check-*.log` exists in this job. Historical `C901 lifespan is too complex (12 > 10)` does not reproduce.
- First inventory run inherited PG overrides: `DRIFT packages/maistro-core/tests: expected 20928, collected 20949`. Scoped and full reruns without those overrides pass; no invented +21 delta.
- Ledger still has `"exit_ready": false`, `"candidate_sha": null`; `--gate` exits 1 as intended.
- No executed evidence of delivered email, browser UI, deployed Entra/Google, exact-payload approval signing, or hosted CI at this candidate. Loopback OIDC/MFA does not prove those.

## What might work next
- Release owner: supply hosted CI and full email/provider/UI/required-signing UAT for both Entra and Google at an exact candidate SHA; then populate the existing ledger and require `--gate` exit 0.
- Preserve canonical settlement and stronger approval refusal; do not equate OIDC `amr=mfa` with a signature over the exact effect.
- Do not redispatch identical local reruns without new artifacts or a concrete failing command. No local production repair is evidenced here.
