# Attempt retrospective — lane L2724, job c6bb324b25284e8db7f4c3a7bf20cae0 (verifier/writer round at 0d1488787d)

## What I tried
- Frozen scope: #2724 only; supplied dispatch snapshot captured 2026-12-13T11:42:55Z; exact starting head 0d1488787d626acae860383489e8dcc8eff5d2be (verified = assignment). Tree inherited clean; only ATTEMPT-RETRO.md changed; no pushes/GitHub mutations.
- Driver triage: job dir has dispatch-context.json/events/manifest/state only — NO check-*.log (8th consecutive round) → driver deterministic-check claims remain UNVERIFIED; re-ran the battery in-lane with correct pipeline exit-code capture (prior rounds' `cmd | tail; $?` pattern would have measured tail, not the gate).
- Dispatch scan: 157 sources, 610 comments; newest #2724 comment is the 11:23:18Z lane retro — no owner certification artifacts (no hosted CI at a candidate SHA, no deployed UAT).
- Re-executed at this exact head: ruff check + format --check (exit 0, 8072 files); CI-exact vulture (exit 0, 1196=1196, unclassified 0); certification preflight --require-admissible (exit 0, ADMISSIBLE 9/9 at 0d1488787d); strict --gate (exit 1, fail-closed reproduced); pack 1 (certification + vectors + canonical settlement + #2719 gateway) 228 passed/1 xfailed; suite inventory exit 0 (21 suites).
- Real-PG legs: container maistro-2724-fe241628-pg (:55560); recovered from InvalidPasswordError by inspecting container env (POSTGRES_PASSWORD=local-certification-only, user postgres) and independently confirmed alembic_version=077 via in-container psql socket before pytest. MAISTRO_REQUIRE_PG_LEGS=1 first run errored on test_pg_invite_store (needs MAISTRO_TEST_PG_DSN, not MAISTRO_TEST_DATABASE_URL); set both → 163 passed, 0 skipped (54.28s), including real subprocess restart legs.
- HITL regression (AC3): durable/capability/negative-kind/paused-index/reassign packs + server -k hitl → 94 passed; member `/v1/hitl/*` routes covered by the 228-pack.
- Verified ledger honesty: docs/testing/issue-2724-certification-evidence.json exit_ready=false, candidate_sha=null, claims={}, untouched since e7678d93fc; strict gate refusal is by design, not a defect.

## What worked
- Full local battery independently reproduced green at 0d1488787d: ruff/format, vulture 1196=1196, ADMISSIBLE 9/9, fail-closed gate exit 1, 228+1x pack, 163 real-PG legs 0 skipped, 94 HITL, inventory 21 suites.
- Pipeline exit-code correction (PIPESTATUS-equivalent via redirect) confirmed strict gate exit 1 — prior rounds' claim reproduced under a stricter method.
- PG credential/DSN recovery was purely environmental (container-owned test DB); no test or production code touched; alembic 077 verified independently of pytest.

## What didn't
- AC4 and the deployed portions of AC1/AC2/DOD remain UNVERIFIED: no green hosted CI at a candidate SHA and no deployed Entra/Google whole-path positive/negative UAT exists in any evidence source reachable from this lane. The lane may not push, so it cannot create hosted CI runs.
- Local composition/source preflight is explicitly "not a deployed-system, real-PostgreSQL or live-provider certification run" (script's own Limits section) — it cannot substitute for AC4.
- No driver check-*.log (8th round); cannot corroborate driver execution claims.

## What might work next
- Release owner must supply: green hosted CI at an exact candidate SHA, and deployed whole-path Entra AND Google positive/negative UAT (delivered email → verified identity → scoped UI → policy-required exact-effect signing → canonical continuation), then record claims via the authorized certification workflow and require `--gate` exit 0 plus a fresh required-PG battery at that candidate.
- Do not weaken gates, do not relabel loopback provider tests as deployed UAT, do not flip exit_ready without genuine artifacts — the fail-closed gate is the protection working as designed.
- A future local-only round should not be dispatched absent new failed local evidence or new owner artifacts; this round independently reproduced the external evidence blocker with corrected exit-code methodology.
- Checked=1 (issue #2724); done=0 certified; skipped=0; errors=2 recovered locally (PG password discovery, MAISTRO_TEST_PG_DSN); next=owner certification artifacts. BLOCKED, not integration approval.
