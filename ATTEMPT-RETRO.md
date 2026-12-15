# ATTEMPT-RETRO — #2724 verifier/writer round (auto-2724-2724-certify-external-interaction-production @ c7df40ef43)
## What I tried
- Frozen scope #2724 only: starting HEAD c7df40ef43f41c18791299ed28c347235009e5d3 (exact assigned head), base 2d35c37280 is the merge parent from e91cbd3100; tree clean at start, no salvage patch needed. No GitHub mutations, no subagents.
- Verified source tree byte-identical to previously validated e91cbd3100 (delta docs-only), then re-ran the battery fresh at this exact SHA instead of inheriting prior claims.
- Full gates: ruff check/format (exit 0, 8158 files), CI-exact vulture 1195=1195, suite inventory 21 ok, durable-table inventory 138 declared, doc links 0 broken, `git diff --check` clean.
- Certification: `--json` exit 0 ADMISSIBLE landed=9/9 certified=false at this SHA; strict `--gate` exit 1 fail-closed as designed (ledger exit_ready=false, candidate_sha=null, claims={}).
- Tests: certification+vectors 188 passed/1 xfailed; `--runxfail` 1 failed — exactly the documented TestInviteReconstructionBoundary reference-store fixture; HITL 169 + core pins 39 passed.
- Real-PG at this exact SHA: fresh DB cert2724_c7df40e on pgvector/pg18 container, alembic zero→077, MAISTRO_REQUIRE_PG_LEGS=1: core legs 31 passed, shipped-door legs 50 passed (0 skipped) — SIGKILL restart, one-use replica races, digest-at-rest anti-vacuity.
- Recorded round in docs/testing/issue-2724-validation-c7df40ef43.md + current-attempt.md; re-checked c7d49bfe's retention-note finding: already reconciled at this head (digest posture, matches alembic 077); no ledger edit made or needed.
## What worked
- Documentation-only head re-validated in full without touching source/tests/ledgers; suite inventory unchanged (21 ok), no inventory-notes delta required.
- Fresh-DB fail-loud protocol caught my own DSN-scheme mistake (`postgresql+asyncpg://` in MAISTRO_TEST_PG_DSN → 31 loud setup errors) before any pass could be banked on a wrong DSN; corrected to plain asyncpg form, 81/81 green.
- All local acceptance legs (AC1/AC2/AC3) reproducibly green at the exact candidate SHA on a migrated real PostgreSQL.
## What didn't
- Job directory again contains no check-*.log (thirteenth consecutive round): driver verification claims unavailable; everything re-executed by the worker.
- AC4 remains blocked: newest captured comments (through 2026-12-15T12:06Z) are other lanes' retros (#2888/#2889) — no owner hosted-CI or deployed UAT artifact; PR #2751 is the owner's vehicle and the lane may not push.
- Strict certification exits 1: "#2724 ADMISSIBLE at c7df40ef43…: landed=9/9 missing=none" — ADMISSIBLE is not CERTIFIED.
## What might work next
- Owner supplies candidate-pinned hosted CI and deployed positive/negative lifecycle UAT for both providers at an exact reachable SHA; do not redispatch scanner/ledger repair without an actual failing scan.
- At that candidate, re-run real-PG legs with MAISTRO_REQUIRE_PG_LEGS=1 (DSN forms documented above), publish AC-by-AC evidence, flip exit_ready via the gate, and rerun strict certification without weakening it.
- Checked 1; certified 0; skipped 0; unexpected errors 0; BLOCKED on external certification evidence.
