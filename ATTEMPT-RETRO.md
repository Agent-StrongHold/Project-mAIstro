## What I tried
- Scoped #2810 to assigned HEAD `6ca72a8e65ed`; inspected supplied check-0..4 logs, captured issue AC1–AC4, proposed native-audio ADR and accepted turn-identity/containment ADRs.
- Corrected `frontend/src/lib/voiceLiveTransport.ts` and `components/VoiceLiveControls.tsx`: interruption telemetry now measures provider speech-event receipt through local Web Audio stop requests, not elapsed reply age.
- Updated `backend/services/voice_live.py` report export to retain the measurement boundary, marking legacy samples unspecified; updated backend, Node transport and browser tests and added inventory note `2810-interruption-measurement.md`.
- Preserved prior checkpoint history in `REPAIR-2810-NOTES.md`; no ledger/grant edits or execution/authorization changes.

## What worked
- Exact requested vulture scan passed twice: 1195 reviewed identities / 1195 findings; unclassified 0. No amendment justified.
- Node transport tests passed 7/7 after fix; fake clock proves two 3ms stop requests yield 6ms even for a 5-second-old reply, with no sample when no playback exists.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 66 passed. Prior-finding root regressions: 52 passed.
- `npx --no-install playwright test --config voice-live.config.ts` from `packages/hive-conductor/tests/e2e`: 6 passed using this worktree's Vite SPA and intercepted voice/chat/provider boundaries.
- TypeScript, npm lint/keyboard, ruff check/format, security inventory, enumerations, frontend typed-client, backend suite inventory (5591 identities) and diff whitespace checks passed.

## What didn't
- Pre-fix regression: `AssertionError [ERR_ASSERTION]: two stop requests take 6ms, regardless of the 5s-old reply` / `undefined !== 6`.
- Initial format check: `1 file would be reformatted`; corrected wrapping, rerun passed.
- Initial guessed containment ADR path: `ENOENT: no such file or directory`; resolved existing path with find and read it.
- Initial checkpoint write replaced existing notes; diff review caught it, and the complete HEAD history was preserved with this round appended.
- Browser harness logged `Project not found` for its synthetic workspace; all six tests passed, but provider interception cannot establish hardware privacy or real native-duplex behavior.
- `git merge-base --is-ancestor 330ca84812cf0ec04d6b28044772de45d4030ffd HEAD` exited 1: assigned develop base is not an ancestor. No speculative merge performed.
- AC1–AC4 remain UNVERIFIED as a whole: no real-provider owner walkthrough, paired device/browser measurements, full physical privacy/failure matrix or owner ratification. Supplied Gate C `in_progress` is not completion evidence.

## What might work next
- Owner/architect reconcile native-duplex graduation with canonical transcript admission/readback; transport still instructs provider `You are a text-to-speech relay.`
- Collect consented real-provider final-SHA AC1/AC3 walkthroughs, paired #2809 task/cost reports and acoustic interruption measurements; distinguish them from the new local stop-request metric.
- Supervisor sync with the supplied develop base and revalidate; obtain hosted Gate C completion on a disposable runner, without destructive install cleanup in this worktree.

## Historical appendix (L2884 round 2, merged from origin/develop `330ca84812`)

## What I tried
- Resolved the preserved develop-sync conflict first: in-progress merge of `0d811a2355` (#2897) with one conflicted `ATTEMPT-RETRO.md` → ours-primary + L2886 appendix, committed `c9935b944d`; then merged the newer `origin/develop` `09ad85d61e` (#2895), same single-file conflict (L2889 retro) → appendices preserved, committed `08d1d18c98`. `git merge-base --is-ancestor origin/develop HEAD` true; `git diff --numstat origin/develop HEAD -- quality/` empty.
- Root-caused every CI failure at `accae6880b` to ONE cause: `scripts/check-stale-baselines.py` built-but-never-wired → `check-reachability.py` exit 1 → `check-reachability-provenance.py` "NEW unreachable module absent from trusted base" → exact-debt-ledger; plus the 4 red reachability tests and the cascade jobs.
- Implemented the retros' consensus (AC-1..4): `scripts/capture-baseline-provenance.py` (capture = real derivation + frontier-pinned row; verify = re-derivation refusing hand-shaped rows), `quality/stale-baseline-inventory.json` registering the golden manifest (frontier 48ec425421), reachability baseline (frontier 78980f73d2; count re-derived 1302→1628 by the real walk, set byte-identical) and egress list (frontier 82da182405); wired gate + verify into `Quality / Reachability` in quality.yml (which also roots both new scripts in the tooling graph, fixing the ratchet without growing the baseline).
- Registered the inventory as a `generated` branch-independence surface; pinned the 2 new job steps in `tests/fixtures/ci_quality_obligations.json`; added 4 documented candidate-authored exceptions in `check-ratchet-provenance.py` for the adapter's re-derivation reads.
- 37 new tests (`tests/test_capture_baseline_provenance.py`, note `2884-stale-baseline-capture-adapter.md` +37): AC-5 loop on the capture side, every hand-edit class refused, in-process coverage keeping both scripts at 96–99% (diff-coverage floors 90/80), production-tree verify as a test.

## What worked
- Single-root-cause diagnosis: fixing the wiring fixed reachability, reachability-provenance, exact-debt-ledger, the 4 tests, and the cascade jobs at once — no ledger grant needed (the two-merge rule made baselining impossible this round).
- The frontier-pinning design (`derived_from_commit` = recomputed last-touch of the declared derivation inputs) made hand-edit detection re-computable instead of trust-based; negative probes on the real tree refused both a stale pin and a hand-pinned staleness silencer.
- Full battery green at `2fd7ea7b42`: gate `ok: 3 artifact(s)`, verify mode, reachability exit 0 (75/1628), ratchet-provenance exit 0 (60 consumers), vulture 1195→1195 exit 0 (CI argv), shipped-surface-truth, suite-inventory 21 suites, ci-quality-split 96 passed, branch-independence, workflow-inventory, doc-links, test-duplicates, merge markers, ruff check+format, full root `pytest tests/` 7349 passed, acceptance-state gate with real Postgres (alembic + `check-ac-state.py --run-tests --ratchet`) exit 0.

## What didn't
- First capture attempt: `capture()` filtered rows against module `SPECS` instead of the passed specs — synthetic rows silently dropped (StopIteration in tests). Fixed to `key in specs`.
- `_walk_unreachable`/`discover()` fail closed on synthetic roots ("declared standalone Python tree(s) contain no production modules"), so the comparator/rewrite tests monkeypatch at the adapter boundary; the real walk/scan stay covered by their own suites + production-tree tests.
- The quality-obligations fixture and branch-independence registry had to be updated in the same change — both gates fail closed on unregistered additions, as designed.

## What might work next
- Hosted CI re-run on `2fd7ea7b42`: the diff-coverage gate inputs are new (99%/98% lines locally) — if `scripts/check-stale-baselines.py`'s subprocess-only coverage bothers the producer, its in-process tests now cover 76/77 lines (only the `__main__` guard misses).
- AC-1 is a floor, not a finish: register more artifacts (suite inventory baseline, contract-markers baseline, radon) by adding specs to `SPECS` — the tooling and gate are ready.
- The reachability row's frontier (78980f73d2) predates the count re-derivation; if the gate feels too coarse, `derivation_paths` could name `scripts/check-reachability.py`'s config sections — deliberately left minimal to avoid double-owning drift the reachability ratchet already polices.
