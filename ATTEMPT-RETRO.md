# Attempt retrospective — #2724 verifier/writer round at a5e192bfed (job ac31d55e5ce34)

## What I tried
- Snapshotted state: clean tree at exact starting head `a5e192bfed` (= prior round's end head); evidence ledger already fail-closed (`exit_ready=false`, `candidate_sha=null`, `claims={}`). Preserved untouched, including pre-existing stash entries (prior-round salvage, not dropped).
- Driver evidence: this round's job dir contains **no check-*.log** (6th consecutive round). Triaged the previously-cited driver failure (job a4641f check-1.log, ruff C901 `lifespan` at `packages/hive-conductor/backend/main.py:213`): it ran at PR-head `fc8b692a` (#2751), not this branch — re-executed `ruff check .` here, exit 0, disproven.
- Dispatch-context scan (157 sources, 598 comments, captured 09:20:57Z): newest #2724 comments end 08:46:51Z, all lane progress/retro posts; **no owner certification artifacts** (no hosted CI at a candidate SHA, no deployed whole-path UAT).
- Focused battery at `a5e192bfed`: `uv sync --locked --all-extras` clean; ruff check + format --check exit 0 (8070 files); CI-exact vulture exit 0 (1196=1196, unclassified 0, no amendment); default certification invocation exit 0 (CI's actual quality.yml path); preflight `--require-admissible` exit 0 ADMISSIBLE 9/9; strict `--gate` exit 1 (fail-closed, `certified=False`); pack 188 passed + 1 xfailed; vectors under `--runxfail` 34 passed + 1 failed = exactly the documented strict xfail; suite inventory exit 0 (21 suites).
- NEW evidence the prior round lacked: **real-PG legs re-executed after the develop sync** — fresh isolated DB, `alembic upgrade head` through `077 (head)`, `MAISTRO_REQUIRE_PG_LEGS=1`: `test_pg_external_continuation_2724.py` + `test_pg_invite_store.py` **19 passed, 0 skipped**; `test_process_restart_2724.py` + `test_pg_external_settlement_replicas.py` **13 passed, 0 skipped** (SIGKILL restart, fresh-process settlement, replay refusal, cross-replica race).
- Wrote docs/testing/issue-2724-validation-a5e192bfede4.md and this retro; committed locally. No tests added/removed (no inventory delta), no ledger/grant edits, no GitHub mutations, no production changes.

## What worked
- All instruments reproduced their expected results at the post-develop-sync head — the #2836/#2841 develop sync introduced no regression into the certification surface, now also proven for the real-PG legs, not just the lint/preflight pack.
- Evidence-first triage: re-running the actual failing driver command at this head disproved the C901 finding instead of inventing a cosmetic refactor.
- Fail-closed semantics verified both directions: `--gate` refuses certification (exit 1) while the strict xfail under `--runxfail` keeps failing, so nothing can be cited as coverage it does not state.

## What didn't
- AC4 (hosted CI at a candidate SHA + deployed whole-path positive/negative UAT: delivered email → Entra/Google → scoped UI → policy-required exact-effect signing → canonical continuation, adversarial refusals) remains UNVERIFIED — no owner artifacts in the 09:20Z dispatch context; not producible in-lane (no push permitted, no deployed provider test bed).

## What might work next
- Release owner supplies hosted CI and deployed whole-path UAT at an exact candidate SHA; only then populate docs/testing/issue-2724-certification-evidence.json (exit_ready/candidate_sha/claims) and require `--gate` exit 0 plus a fresh required-PG battery at that candidate.
- Do not repeat local batteries or scans absent new owner artifacts or an actual failing command; do not weaken certification, reclassify loopback/provider-test coverage as deployment, or amend the passing vulture ledger (1196=1196). After any future develop merge, re-diff `quality/` row counts against origin/develop (vulture multiset) before trusting the tree; note both DSN vars take plain asyncpg `postgresql://` form (`MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL`) and alembic needs `DATABASE_URL`.
- Checked=1 issue; done=0 certified; skipped=0; errors=0 unexpected; next=owner certification artifacts. Verdict BLOCKED; local commits are handoff only, not integration approval.

## Historical appendix — prior L2724 repair round (afa7e248c7, writer job fc78fe25245f, full text at commit a5e192bfed)
- Diagnosed and completed an inherited interrupted develop-sync merge (MERGE_HEAD=c205346872 #2836; resolved retro-only conflict, committed afa7e248c7); quality/ ledger drift vs develop proven zero.
- Disproved the inherited driver C901 finding (ran at PR-head fc8b692a, not this branch); focused battery green at afa7e248c7 (ruff/format, CI-exact vulture 1196=1196, preflight ADMISSIBLE 9/9, gate fail-closed exit 1, 188+1x pack, 21-suite inventory); AC4 owner-side BLOCKED.

## Historical appendix — prior L2724 verifier round (c77d7912db, full text at commit 1268b80c63)
- Docs-only delta from battery head a0cdb783af proven; focused battery green at c77d7912db; AC4 owner-side BLOCKED.

## Historical appendix — retro from origin/develop c205346872 (#2824 salvage + develop-sync round, writer job d08f4b77bbc7, full text at commit c205346872)
- Salvaged a mid-merge develop sync (d1564fe1e2); exact-debt-ledger re-proven with CI argv at 5bb8cea87f; criteria 2–4 of #2824 remain blocked on a vulture grant that must land on develop first (two-merge rule) and on a governed one-shot completion seam.
