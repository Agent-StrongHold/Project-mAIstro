## What I tried
- Froze #2724 only at assigned HEAD c77d7912db991e1ee017960a81b7c9f913f6d398, base d1564fe1e275096b32e45b025d86ffc549932d8f. `git log --oneline -12`, `git status --porcelain`, `git diff --stat` all clean at start; `git merge-base --is-ancestor d1564fe1… HEAD` exit 0 and `origin/develop` = d1564fe1e2, so no develop-sync conflict exists.
- Diagnosed the immediate prior attempt: job 8eab8ffd result.json shows `success: false, failure_kind: "rate_limited"` (provider 413 ITPM ~1s after start, `checks: []`) — it did zero work, so this round inherited only context, not claims.
- Read supplied dispatch-context.json (147 sources, captured 06:45Z): latest issue comments are agent retros (04:06Z/05:40Z/06:16Z); no new owner artifacts. Changed strategy accordingly: instead of re-running the full battery, proved a docs-only delta from the battery head a0cdb783af (`git diff a0cdb783af HEAD --stat` = 2 doc files only) and executed a focused fresh battery at the assigned head.
- Executed in-lane (no check-*.log exists in job dir 7d11cc818b…): ruff check + format (exit 0, 8064 files), CI-exact vulture (exit 0, 1196=1196), default certification preflight (exit 0, ADMISSIBLE 9/9), strict `--gate` (exit 1, certified=False — fail-closed reproduced), vector/certification pytest pack (188 passed, 1 xfailed, ~41s), suite inventory (exit 0, 21 suites).
- Caught and corrected a measurement error mid-round: exit codes piped through `tail` report tail's status, not the tool's; re-ran gate/vulture/preflight with output redirection to capture true exit codes before recording evidence.
- Wrote docs/testing/issue-2724-validation-c77d7912db.md and this retrospective; committed locally. No tests added/removed (no inventory delta), no ledger/grant edits, no GitHub mutations, no production changes.

## What worked
- Docs-only-delta strategy: `git diff a0cdb783af HEAD --stat` proves nothing executable changed since the full green battery (425+1x, real-PG legs) at a0cdb783af, so carry-over is valid and the round stayed cheap.
- Strict gate reproduced fail-closed at the exact assigned SHA: `--gate` exit 1 with `- Verdict: **ADMISSIBLE** (admissible=True, certified=False)`; default preflight exit 0 (honest non-claim) — matches all prior rounds and explains why CI can be green while certification is not.
- Vector/certification pack re-executed green at this SHA: 188 passed, 1 xfailed. Vulture 1196 reviewed = 1196 findings, unclassified 0 — no dead-code defect reproduces, no ledger amendment justified.
- `uv sync --locked --all-extras` resolved cleanly; confirmed `maistro_server` resolves via pytest `pythonpath` config, so a bare import failure outside pytest is not a defect.

## What didn't
- Hosted CI at a candidate SHA and deployed whole-path positive/negative UAT (delivered email → Entra/Google → scoped UI → policy-required exact-effect signing → canonical continuation, adversarial refusals) remain UNVERIFIED — no owner artifacts in the dispatch context; this cannot be produced in-lane.
- Supplied job directory again contains no `check-*.log` (fourth consecutive round); driver verification unavailable, treated as absent evidence rather than a pass.
- First gate run recorded GATE-EXIT=0 through a `tail` pipe — wrong; corrected before anything was documented. Lesson recorded for the next attempt.

## What might work next
- Release owner supplies hosted CI and deployed whole-path UAT at an exact candidate SHA; only then populate docs/testing/issue-2724-certification-evidence.json (exit_ready/candidate_sha/claims) and require `--gate` exit 0 plus a fresh required-PG battery at that candidate.
- Do not repeat local batteries or scans absent new owner artifacts or an actual failing command; do not weaken certification, reclassify loopback coverage as deployment, or amend the passing vulture ledger.
- Checked=1 issue; done=0 certified; skipped=0; errors=0 unexpected; next=owner certification artifacts. Verdict BLOCKED; the local docs commit is handoff only, not integration approval.
