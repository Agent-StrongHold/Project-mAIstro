# Attempt retrospective — #2724 repair round at afa7e248c7 (writer, job fc78fe25245f)

## What I tried
- Diagnosed the inherited worktree: an interrupted develop-sync merge (MERGE_HEAD = origin/develop c205346872, "Split maistro-bootstrap (#2836)") with one unmerged path (ATTEMPT-RETRO.md) and all #2836 content already staged. `git ls-tree MERGE_HEAD` proved the #2824 files come from develop itself, not foreign work.
- Resolved ATTEMPT-RETRO.md by keeping the L2724 retro primary and appending develop's #2824 salvage retro as a labeled historical appendix (pattern from 9eabee5180 here and 5bb8cea87f on develop); committed merge afa7e248c7. Zero quality/ drift proven: only branch-side durable-table-retention.json rows differ from develop; vulture-baseline.json rows identical (multiset preserved); merge touched no quality file vs 1268b80c63.
- Attributed the prior driver failure precisely: job a4641f check-1.log has ruff `C901 'lifespan' is too complex (12 > 10)` at packages/hive-conductor/backend/main.py:213, run at PR-head fc8b692a (#2751), not this branch. Re-ran `ruff check .` at the merged head: exit 0, `All checks passed!` — not reproducible; no cosmetic refactor invented.
- Dispatch-context scan (147 sources, captured 08:35–08:36Z): newest #2724 comments end 07:24:55Z, agent posts only; no owner certification artifacts. Prior job 8d3cf failed on provider error with `checks: []` (zero work). Standing consensus respected: no full battery re-run; focused battery executed at the merged head.
- Focused battery at afa7e248c7: `uv sync --locked --all-extras` clean; ruff check + format --check exit 0 (8069 files); CI-exact vulture exit 0 (1196=1196, base c205346872, candidate afa7e248c7, unclassified 0, no amendment); preflight exit 0 ADMISSIBLE 9/9; strict `--gate` exit 1 (`admissible=True, certified=False`, fail-closed); pytest pack `tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py` 188 passed + 1 xfailed (~44s); suite inventory exit 0 (21 suites). Ledger left at exit_ready=false, candidate_sha=null, claims={}.
- Wrote docs/testing/issue-2724-validation-afa7e248c7.md and this retro; committed locally. No tests added/removed, no ledger/grant edits, no GitHub mutations, no production changes.

## What worked
- The develop-sync salvage resolved cleanly: conflict was retro-only; every instrument reproduced its expected result at the new head (preflight honest non-claim, gate fail-closed, vulture 1196=1196 against the NEW base c205346872, 188+1x pack, 21-suite inventory) — the sync introduced no regression into the certification surface.
- Evidence-first failure triage: running the actual failing command at this head disproved the C901 finding instead of guessing a refactor (it belonged to PR #2751's head fc8b692a).

## What didn't
- AC4 (hosted CI at a candidate SHA + deployed whole-path positive/negative UAT: delivered email → Entra/Google → scoped UI → policy-required exact-effect signing → canonical continuation, adversarial refusals) remains UNVERIFIED — no owner artifacts in the 08:36Z dispatch context; cannot be produced in-lane.
- Fifth consecutive round with no driver check-*.log in the supplied job directory; driver verification again unavailable, treated as absent evidence.

## What might work next
- Release owner supplies hosted CI and deployed whole-path UAT at an exact candidate SHA; only then populate docs/testing/issue-2724-certification-evidence.json (exit_ready/candidate_sha/claims) and require `--gate` exit 0 plus a fresh required-PG battery at that candidate.
- Do not repeat local batteries or scans absent new owner artifacts or an actual failing command; do not weaken certification, reclassify loopback coverage as deployment, or amend the passing vulture ledger. After any future develop merge, re-diff quality/ row counts against origin/develop (vulture multiset) before trusting the tree.
- Checked=1 issue; done=0 certified; skipped=0; errors=0 unexpected; next=owner certification artifacts. Verdict BLOCKED; local commits are handoff only, not integration approval.

## Historical appendix — prior L2724 verifier round (c77d7912db, full text at commit 1268b80c63)
- Docs-only delta from battery head a0cdb783af proven; focused battery green at c77d7912db (ruff/format, vulture 1196=1196, preflight ADMISSIBLE 9/9, gate fail-closed exit 1, 188+1x vectors, inventory 21 suites); AC4 owner-side BLOCKED.

## Historical appendix — retro from origin/develop c205346872 (#2824 salvage + develop-sync round, writer job d08f4b77bbc7, full text at commit c205346872)
- Salvaged a mid-merge develop sync (d1564fe1e2); exact-debt-ledger re-proven with CI argv at 5bb8cea87f; criteria 2–4 of #2824 remain blocked on a vulture grant that must land on develop first (two-merge rule) and on a governed one-shot completion seam.
