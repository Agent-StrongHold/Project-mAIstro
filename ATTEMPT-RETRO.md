## What I tried
- Frozen scope: #2724 only; assigned HEAD `ed6e66cd82c10009b5f5a5e7eaf8d330647dfbe2` (starting tree clean, no salvage patch); base `330ca84812cf` verified ancestor. Prior implementation preserved, not restarted.
- Diagnosed prior attempts: job `99c378feabcf` (immediately prior) died ~2 s in to a provider 429 quota error with `checks: []` — no validation work done; earlier rounds were blocked on owner AC4 evidence, not on a local defect.
- Supplied job directory had NO driver `check-*.log` files; all checks re-executed locally by this worker (logs written to `/home/dev/maistro/jobs/c5dccdbc7c2844ff8239a8f324cf3f23/`).
- Checked all 736 captured comments through `2026-12-15T06:00:21Z`: newest are lane retros only — no owner CI/UAT artifact. Reviewed the ledger, ADR-081226-69ee, certification script contract; no execution/authority change made.
- Ran the full focused battery at this exact head: cert `--json` (ADMISSIBLE 9/9, exit 0) and `--gate` (exit 1 as designed); CI-exact vulture 1195=1195; ruff check/format; interaction pack (111 passed/21 PG-gated skips); cert+adversarial vectors (188 passed/1 xfailed); hive HITL (169 passed); suite inventory (21 ok); doc links; `git diff --check`.
- New evidence this round: fresh PG18 database `cert2724_ed6e66cd`, `alembic upgrade head` zero → 077 (the A10 #2724 migration), then the seven-path real-PG pack with `MAISTRO_REQUIRE_PG_LEGS=1` — 47 passed, 0 skipped, including SIGKILL uvicorn restart and one-use replica races. First real-PG execution at this candidate.
- Wrote `docs/testing/issue-2724-validation-ed6e66cd.md`, prepended this round to `docs/testing/issue-2724-current-attempt.md`, rewrote this retrospective. No tests, source, or quality-ledger files changed; suite inventory unchanged → no `inventory-notes` delta required.

## What worked
- Certification preflight ADMISSIBLE (landed=9/9) at the tested SHA; strict gate honestly refuses (exit 1) while the ledger claims nothing — gate and ledger mutually consistent.
- Real-PG legs green at this candidate: 47 passed / 0 skipped on alembic 077 (previous 47-pass run was at `59fa9e59a4`; this is current-candidate evidence).
- Every local gate green: vulture 1195=1195, ruff exit 0 ×2, 111+188+169 pytest nodes passed, suite inventory and doc links exit 0.
- AC3 (internal HITL regression) proven at this exact candidate; AC1/AC2 adversarial vectors executed locally with real PG.

## What didn't
- AC4 stays BLOCKED: no owner-supplied candidate-pinned hosted CI and no deployed email → Entra AND Google → scoped UI → exact-effect signing UAT exists in the supplied dispatch; the lane may not push or manufacture claims, and hand-editing the claims ledger is forbidden by the ledger's own contract.
- AC1/AC2 deployed certification and DoD remain UNVERIFIED: ADMISSIBLE is a composition preflight, not a deployed-system or live-provider certification (`--gate` exit 1 records exactly this).

## What might work next
- Owner supplies green hosted CI at the pinned candidate SHA plus deployed positive/negative UAT for both providers (scoped UI, policy-required signing).
- At that candidate: re-run the real-PG legs with `MAISTRO_REQUIRE_PG_LEGS=1` (plain-form `MAISTRO_TEST_PG_DSN`; the dialect form is rejected by asyncpg) and the strict certification; publish evidence without weakening the gate.
- Do not dispatch another speculative ledger repair absent an actual failed scan or new external artifacts. Checked 1; certified 0; skipped 0; unexpected errors 0; BLOCKED on external owner evidence.
