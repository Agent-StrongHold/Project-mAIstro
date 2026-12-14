# Issue #2724 — verifier/writer round at c77d7912db

## Frozen scope and starting evidence

- One assigned item: #2724; branch `auto-2724-2724-certify-external-interaction-production`; starting HEAD `c77d7912db991e1ee017960a81b7c9f913f6d398`; supplied base `d1564fe1e275096b32e45b025d86ffc549932d8f`.
- `git log --oneline -12`, `git status --porcelain` (empty) and `git diff --stat` (empty) at start: clean tree, preserved history, no salvage needed.
- `git merge-base --is-ancestor d1564fe1e275096b32e45b025d86ffc549932d8f HEAD` exits 0; `git rev-parse origin/develop` = `d1564fe1e2…`, so the develop sync is intact and no sync conflict exists this round.
- Prior job `/home/dev/maistro/jobs/8eab8ffd18bb4e719d7cef6417b68543/result.json` records `success: false`, `failure_kind: "rate_limited"` (provider 413 ITPM one second after start) with `"checks": []` — it performed zero work; its prior-attempt context is inherited but none of its output is evidence.
- Supplied current job directory `/home/dev/maistro/jobs/7d11cc818b54414ab7d73d10463db5b2` contains **no `check-*.log`** — driver deterministic checks are unavailable again, so all evidence below was executed in-lane this round, not inherited.
- Dispatch context captured 2026-12-13T06:45Z (147 sources). Issue comments end with agent retros (04:06Z, 05:40Z, 06:16Z); **no new owner artifacts** (no hosted CI, no deployed UAT, no ledger update) appeared since the previous round. Per the standing consensus, the full battery was not re-run; a focused battery delta is proven instead (next section).

## Battery-delta proof and fresh executed checks (this round)

- `git diff a0cdb783af HEAD --stat`: exactly `ATTEMPT-RETRO.md` + `docs/testing/issue-2724-validation-a0cdb783af.md`, 2 files, docs-only. The full green battery therefore carries over from `a0cdb783af` (recorded in `docs/testing/issue-2724-validation-a0cdb783af.md`: 425 passed + 1 expected xfail across vector/server/core/HITL selections, real-PG legs via the issue-owned container, ruff/format/inventory clean). Nothing executable changed since.
- `uv sync --locked --all-extras`: clean resolve (465 packages). Note: `maistro_server` resolves through the pytest `pythonpath` config (`pyproject.toml` `[tool.pytest.ini_options] pythonpath`), not site-packages — a bare `import maistro_server` failing outside pytest is expected and is not a defect.
- `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0, 8064 files already formatted.
- CI-exact vulture `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, `1196 reviewed identities -> 1196 findings` (baseline `d1564fe1e275`, candidate `c77d7912db99`), unclassified 0. No dead-code repair or ledger amendment justified.
- Default certification check `uv run python scripts/check-external-interaction-certification.py`: exit 0, `#2724 ADMISSIBLE at c77d7912db991e1ee017960a81b7c9f913f6d398: landed=9/9 missing=none` — the honest non-claim remains permitted.
- Strict gate `uv run python scripts/check-external-interaction-certification.py --gate`: **exit 1**, `- Verdict: **ADMISSIBLE** (admissible=True, certified=False)`. Fail-closed behavior independently reproduced at the exact starting SHA; `quality.yml`'s default (non-gate) invocation is what CI runs, which is why CI is green while certification is not.
- Certification ledger `docs/testing/issue-2724-certification-evidence.json`: `exit_ready: false`, `candidate_sha: null`, `claims: {}` — unchanged, an explicit non-claim, left untouched as instructed.
- Focused pack `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q`: **188 passed, 1 xfailed** in ~41s (exit 0). The xfail (in-memory reconstruction) is not certification evidence; the real-PG restart leg of the previous round stands separately.
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match, 0 byte-identical/redundant files. No tests added or removed this round, so no `docs/testing/inventory-notes/` delta is required.
- `git status --porcelain` after the battery: only the two documentation files written for this round.

## Acceptance disposition

| Criterion | Fresh executed evidence this round | Limit |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links fail safely | Docs-only delta proven since the battery head; 188-pass vector/certification pack re-executed green at `c77d7912db` | Deployed lifecycle (real email, real Entra/Google, deployed UI) UNVERIFIED |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Vector pack includes the adversarial vectors and passes at this SHA | Deployed provider/UI/signing ceremony UNVERIFIED |
| AC3: internal HITL preserved | Carried green from `a0cdb783af` battery (90 backend HITL + fail-closed core verdicts + internal-door vector); nothing executable changed (docs-only delta proven) | Not re-executed this round; delta proof makes carry-over valid |
| AC4: exact SHA and CI/UAT evidence | Exact local SHA `c77d7912db991e1ee017960a81b7c9f913f6d398` published; strict `--gate` exit 1 reproduced | Hosted CI at a candidate SHA and deployed whole-path positive/negative UAT (delivered email → Entra/Google → scoped UI → policy-required exact-effect signing → canonical continuation) UNVERIFIED — owner-side |
| DOD: merged production path, executable tests, canonical authority | 9/9 prerequisite surfaces ADMISSIBLE; executable pack green; no parallel authority introduced; no production changes this round | Whole-path certification not established; no closure claim |

## Handoff

BLOCKED on owner certification artifacts, exactly as the three previous rounds. Leave `exit_ready: false`, null candidate and empty claims unchanged. The release owner must supply hosted CI at an exact candidate SHA plus deployed whole-path positive/negative UAT for both Entra and Google (delivered email, scoped UI, policy-required exact-effect signing, adversarial refusals); only then populate the ledger and require `--gate` exit 0. Do not re-run local batteries without new owner artifacts or an actual failing command; do not weaken the gate, reclassify loopback/provider-test coverage as deployment, or amend the passing vulture ledger. Checked=1, done=0 certified, skipped=0, errors=0 unexpected; next=owner certification artifacts.
