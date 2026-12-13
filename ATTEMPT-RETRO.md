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

## Historical appendix — retro from origin/develop c205346872 (#2824 salvage + develop-sync round, writer job d08f4b77bbc7)

# Attempt retrospective — #2824 salvage + develop-sync round (writer, job d08f4b77bbc7)

## What I tried
- Salvaged the preserved mid-merge develop sync: `MERGE_HEAD` was `origin/develop` (`d1564fe1e2`, #2841 pack search) with one unmerged path. Resolved `ATTEMPT-RETRO.md` by keeping this lane's retro primary and the incoming #2829 / L41 retros as labeled appendices; committed merge `5bb8cea87f` (all #2829/#2841 content staged cleanly, nothing discarded).
- Re-proved `exact-debt-ledger` (the assigned CI gate) with CI's exact argv at merged head `5bb8cea87f`, `RATCHET_BASE_REV=origin/develop`: `scripts/check-ratchet-provenance.py`, `scripts/check-shipped-surface-truth.py`, `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — all exit 0 (1196/1196 reviewed, unclassified 0, 56 provenance consumers, reachability green).
- Re-proved the named root tests: `tests/test_check_bootstrap_boundary.py tests/test_check_reachability.py tests/test_reachability_baseline_identity.py tests/test_check_required_checks.py` → 130 passed; `packages/maistro-bootstrap/tests` → 278 passed/5 skipped; Hive `test_api.py -k install_` → 3 passed; boundary gate OK (12/8); model-egress OK (16 callers); suite inventory OK; ruff check + format --check clean; SPEC-180 CLI `--json` probe parsed `maistro_install_plan` (kind=maistro_install_plan, 5 shell_commands).
- Re-verified the criteria-2 blocker against the NEW base: 0 of 104 base vulture grants touch bootstrap/install; banked wizard identities live at `maistro_bootstrap/...` paths (`delivery.py::PINNED_IMAGES`, `session.py::get_session_defaults`, `bootstrap-builder-surface` regex pins bootstrap paths); `_enforce_trusted` reads baseline+authorizations from the merge base → relocation renames rows into unauthorized new debt; grant must land on develop first (two-merge rule), which this lane cannot do.
- Checked the sibling-lanes seam: `maistro-core/src/maistro/factory/completion.py` is eval finish_reason semantics (#2625), not a governed one-shot completion client — criteria 3-4 stay blocked on the lanes issue; issue non-goals forbid building the replacement here.

## What worked
- Develop sync completed with zero content loss; tree clean after commit `5bb8cea87f`.
- All three exact-debt-ledger steps and the four previously-failing reachability/boundary root tests pass at the merged head with CI's exact arguments — the reported gate failure is not reproducible locally at `5bb8cea87f` + base `d1564fe1e2`.
- Criterion 1 (boundary gate + negative tests) and criterion 5 (empty wizard/route diff vs base; CLI + HTTP parity tests) hold at the merged head. Scope item 2 (loop frozen/deprecated with retirement date) is committed in the branch's builders docstrings.
- CLI negative probe: invented top-level answer keys are rejected by name (`extra="forbid"`), confirming #810 behavior.

## What didn't
- Criteria 2-4 remain unmet and structurally blocked, now re-verified against base `d1564fe1e2`: relocation = renamed banked vulture identities = unauthorized new debt under the two-merge rule; no grant may be edited in this lane; no governed-completion seam exists to migrate consumers onto; deleting the loop before migration would break criteria 3-4 rather than satisfy them.
- First CLI probe failed with "unknown install-answer key(s): stack, workspace" — my invented YAML keys, not a product defect; fixed by using the flat `InstallAnswersV1` schema.

## What might work next
- Owner/coordinator: land a reviewed vulture grant on develop covering the wizard identities' post-relocation paths, then this branch merges develop and relocates the wizard to `packages/maistro-install` (SPEC-180 parity tests move with it; boundary PKG set + suite inventory updated).
- After the sibling pack-driven lanes issue lands: migrate core/RSI/evolve consumers off `maistro_bootstrap.builders`, delete the loop, drop the `builders` extra, prune the two `quality/model-egress.json` rows, re-run `check-model-egress.py` + exact-debt-ledger with CI argv.
- Re-run hosted CI on PR #2836 at this lineage; all previously failed checks should pass (exact-debt-ledger re-proven locally here).

## Historical appendix — retro from origin/develop d1564fe1e2 (#2829 repair round, writer)
- Resolved the preserved develop-sync conflict (origin/develop b51b303cfa), 41-draft.md merged cleanly (`11ca101c4c`); fixed regenerated `types.gen.ts` gap for the two pack-promotion routes (`e30b67445b`); proved exact-debt-ledger + full acceptance suites (hive backend 5426, root tests/ 7123, maistro-core 19422; PG legs on disposable pgvector:pg18); SAST Medium+ 0; frontend lint+build pass.
- Residual: pack proposal sources stay deterministic proxies until the pack contract issue lands; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout (retirement 2027-03-31); run PG legs on a disposable container, never the shared stack DB while `maistro-hive-conductor` runs.

## Historical appendix — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment validated (check-doc-links.py 0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.
