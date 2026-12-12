## What I tried
- Preserved the clean branch at `2f555c98d84909b8196d78ba94b88aec98ccdef3`; read history, dispatch snapshot, prior result and retrospective before editing. Processed only issue #2724.
- Read repository instructions, accepted Graph/runtime ADRs and the proposed asynchronous-interaction ADR; inspected shipped OIDC composition, canonical forwarding and adjacent tests.
- Ran exact CI vulture scan, promotion-surface gate, full-tree ruff check/format check, suite inventory, certification preflight and strict certification gate.
- Ran focused core OIDC/principal/forwarding tests, server gateway/composition tests, certification/vectors tests and internal HITL regression.
- Restarted the prior lane's stopped PG18 container `maistro-2724-fe241628-pg`, resolved its port, confirmed alembic 077, ran upgrade head and mandatory-PG tests; stopped it afterward without deleting data.
- Added `docs/testing/issue-2724-validation-2f555c98d8.md`; no source/tests/quality-ledger changes because no current repairable defect reproduced. No test addition means no inventory delta.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1196 reviewed identities / 1196 findings, `unclassified: 0`, exit 0; ledger amendment unjustified.
- `uv run python scripts/check-promotion-surface.py`: `promotion surface: ok`; prior OIDC settings-boundary repair holds.
- `uv run ruff check .` and `uv run ruff format --check .`: exit 0, 8037 files formatted. Historical `C901 lifespan` error in supplied prior check log does not reproduce.
- `uv run python scripts/check-suite-inventory.py`: 21 suites / 41291 unique nodes, exit 0.
- Focused core tests: 50 passed; server gateway/composition: 39 passed; mandatory real-PG pack: 31 core + 10 server passed, zero skips.
- Certification/vectors: 188 passed, 1 strict expected failure for in-memory reference reconstruction (not certification evidence); hive-conductor `-k hitl`: 90 passed, zero skips.
- Total executed: 408 passed, 1 xfailed. Certification preflight exit 0: `ADMISSIBLE`, 9/9 landed surfaces at the exact starting SHA.

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate`: exit 1, `ADMISSIBLE (admissible=True, certified=False)`; ledger honestly retains `exit_ready: false`, `candidate_sha: null`, `claims: {}`.
- Current supplied job directory has no `check-*.log`: "not found; skipped". No driver pass inferred.
- Local ASGI/pool-reconstruction/loopback-JWKS tests cannot prove deployed email delivery, Entra AND Google browser UAT, scoped UI, policy-required signing, full process restart, or hosted CI at this candidate. These are environment/evidence blockers, not vulture debt.
- Earlier no-artifact/provider-quota failures and repeated local passes do not remove those owner-side prerequisites; broad speculative code or ledger edits would not help.

## What might work next
- Authorized release operator: obtain hosted CI at a pinned candidate and deployed whole-path Entra AND Google UAT, including email, scoped UI, policy-required exact-payload signing, graph continuation and adversarial/restart/cancellation cases.
- Repair actual observed failures; publish exact SHA/evidence. Only then record authentic certification claims and require `--gate` to pass. Do not flip the ledger merely to pass CI.
- Retain existing URL-token carriage and undecided invite-retention risks for owner assessment; no claim of resolution here.
- Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0 reproduced repairable defects; next=owner-hosted CI/UAT. Verdict BLOCKED; no push/merge/GitHub mutations.
