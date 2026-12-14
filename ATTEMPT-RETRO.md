## What I tried
- Scoped this round to #2810 at exact assigned HEAD 4e153c7cfd6650a39e6b30777e05decc67c99c0c; initial tree clean. Read supplied issue body, check-0..4 logs, prior result, relevant voice/session ADRs and adjacent production/tests.
- Independently ran the exact vulture CI command, focused backend pytest, ruff lint/format, security inventory, enumeration and frontend typed-client gates, and frontend transport Node tests.
- Updated only REPAIR-2810-NOTES.md and ATTEMPT-RETRO.md. Preserved previous repair notes; no production/test/ledger/grant changes justified by the named gate.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0; 1196 reviewed identities / 1196 findings, zero unclassified.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 66 passed.
- `uv run ruff check .` and `uv run ruff format --check .`: passed (7995 formatted files).
- `uv run python scripts/check-security-inventory.py`, `scripts/check_enumerations.py`, `scripts/check-frontend-typed-client.py`: all passed; stale dispatch failures do not reproduce.
- `cd packages/hive-conductor/frontend && node --test tests/voice-live-transport.test.mjs`: 3 passed; exercises shipped transport with browser I/O doubles.
- Driver logs also show dependency sync, lint, format, 66 tests and backend inventory passing. No destructive git or remote mutations.

## What didn't
- Graduation remains UNVERIFIED: ADR-121226-9f2e:116 says "Real-provider walkthrough still required"; :117 says "Paired device/browser scenario reports not yet collected."; :118 says "Real-browser audio-privacy verification still required."; :119 says "Owner ratification outstanding; recommendation cannot be self-accepted."
- Gate C supplied status is "in_progress", not a failed command. No canonical-install failure was supplied to repair. Hosted completion remains UNVERIFIED.
- Doubled transport/provider tests cannot establish real microphone egress, native-provider compatibility, paired user outcomes or owner acceptance. No provider/browser evidence was produced in this attempt.

## What might work next
- Owner: configure a consented real native provider on the final SHA; record two hands-free turns, natural barge-in, text/voice roundtrip, End and authorized artifact comparison.
- Collect paired task/device/browser reports plus actual outgoing-audio, mute/end/background, credential/membership and late-completion checks for AC2–AC3.
- Owner: review the proposed ADR versus #2809 and ratify/reject graduation; obtain final-SHA Gate C completion. Do not repeat deterministic gates as a substitute for these missing prerequisites.

---

## Appendix: L2827 fusion round retro (from origin/develop merge fb5ff64db2, #2839 Best-of-N fusion)

# ATTEMPT-RETRO — #2827 repair round 7 (L2827): the five verifier findings fixed with executed evidence

## What I tried
- Resolved the moved develop base first: merged `origin/develop` `48254f8d24` (#2869 M3-E workshop packs) into the branch; single `ATTEMPT-ROTRO`-file conflict resolved L2827-primary with the #2869 round as a labeled appendix → `81ecc50aea`; `git diff --numstat origin/develop -- quality/` = 0+/1− (the documented `overall` row only).
- Confirmed all five verifier findings real at this head by reading the code (`fusion_test_run.py` out-model + substring counter, `fusion_judge.py:131-153` verbatim `test_results`, `fusion_merge_back.py` uncontained join, `fusion_fan_out.py` unused budget/hardcoded resolver/`run_id is not None` counting, `fusion_propose.py` judge metadata from `candidates[0]`).
- **F1**: fixed within the canonical immediate-predecessor by-field-name merge (executor untouched): `FusionTestRunOut` emits judge-shaped `candidates` (TestResult dump + lane metadata + lane child-run work content), `FanOutLane` captures the child run's terminal completed node output, `FusionJudgeOut` forwards `test_results` and the offline ranking passes through lane-recorded `file_changes`/hunks (inventing nothing), `FusionProposeIn` reads judge metadata from the judge output's own fields, `FusionProposeOut` carries top-level `ranked_candidates` for decide. Live probe on the bare seed: fan_out 4 completed lanes → test_run 4 candidates → judge 4 ranked (fallback_used recorded) → propose 4 ranked + 4 test_results_by_lane + real judge metadata (all were empty before).
- **F2**: `_anonymized_test_results` recursively scrubs lane identity (drops lane_id/run_id keys, scrubs the lane id out of free text wherever it sits, including list-shaped records — the list case was a real hole caught by the extended probe). Old-vs-new probe: 3 leaks (lane_id, run_id, worktree path) → 0.
- **F3**: `_apply_hunks_to_file` refuses paths resolving outside the merge worktree (absolute, `..`, symlink-out) with status `error`; the verifier's own `../escaped.txt` probe now returns refused with nothing written; symlink and absolute-path tests added.
- **F4**: pytest counts parse from numeric summary wording (`3 passed` → 3; a warning's "error" is not a failure); `_required_tests_passed` fails closed (missing/verdict-less → cannot outrank proven).
- **F5**: `total_budget_seconds` bounds the fan-out (stage deadline + per-lane `asyncio.timeout`, budget-exhausted lanes recorded without a worktree); template lane graphs receive brief/pack_id/lane_id/worktree_path as launch inputs recorded in the admission snapshot (`durable_graph_launch_provenance(inputs=...)`, so the durable launch-state contract holds); the default lane node resolver resolves the node's own kind; the fallback lane graph became an executable no-op (`transform.alias_keys`) because the old `agent.spawn_harness` placeholder could never validate; a FAILED child Run is no longer counted as launched.
- Un-masked the crash-recovery replay: the HITL answer now names only hunk index/decision — content and provenance are asserted to come from the pipeline-produced proposal (lane template → test_run → judge → propose → decide → merge-back), replacing the answer-injected content that masked the stage-2→3 disconnect.
- Fixed collateral gate findings from my own edits: radon C(11) blocks split (`_offline_file_provenance`/`_lane_recorded_hunks`, `_apply_hunks_to_lines`), the budget test's clock made to actually exhaust, and the radon split's lost `hunks_applied` local read restored to the base-authorized shape — vulture then passed with **no ledger amendment**.

## What worked
- The by-field-name merge contract made the wiring fix local to the fusion nodes: every stage now emits exactly the fields its successor consumes, verified by a live `run_durable_graph(fusion_seed())` probe in a throwaway repo (4 lanes/4 candidates/4 ranked/4 test_results_by_lane, decide paused) — the exact probe the verifier used.
- Non-vacuity probes: old judge code from git HEAD imported side-by-side leaked lane_id/run_id/worktree path (True/True/True) while the new scrub returns 0; the traversal probe refuses where the old code wrote `pwned` outside the worktree.
- Coverage discipline: scoped `coverage run --branch` over the fusion files with their dedicated tests found two uncovered branches of my own new code and a test passing via the wrong path (constant-clock mock), all fixed before commit.

## What didn't
- First probe attempt ran the seed against the monorepo checkout and timed out (lane worktrees of the whole tree + full pytest per lane) — probes must run in a throwaway repo, as the tests do.
- Two gates failed on my own first-pass code and were fixed rather than banked: radon (two C(11) blocks) and vulture (the refactor orphaned the `hunks_applied` name-read; amending the ledger cannot authorize candidate-introduced debt, so the base-authorized shape was restored instead).
- The bare-seed pipeline still ends with empty `proposed_files` — honest: template-less lanes record no work content; non-empty proposals need a pack-driven lane graph (proven by the crash-recovery template-path test). Hosted CI has not run on the new head; integration-scope surfaces (docker-build, hive-conductor-e2e, wheel-imports) remain locally unproven, as in all prior rounds.

## What might work next
- Hosted CI re-run on `d8c84afbaf`: fusion src/tests are the PR's only product diff; all local gates are green with CI's own argv (ruff, format, mypy 1224 files, radon 124→124, vulture exit 0, suite inventory 21091 = recorded +19 note, promotion surface, direct effects, reachability, merge markers, test duplicates, ratchet provenance, graph suite 2740 + hive parity).
- The owner decision recorded in round 5 (first-fire inline consumption seam for multi-node schedule Runs, without a second execution authority) remains open.

## Historical appendices (full text preserved in git history at `59456be83e`/`81ecc50aea`)
- **Round 6 (`ee8ad91bc1`)**: develop sync to `f5bf1e6b1d` + unrecorded fan-out template-test delta (+2) recorded; all AC test files re-passed.
- **Round 5 (`cf5be8d`)**: diff-coverage gate fixed with 34 node-behavior tests; AC1–AC7 verified first-hand by the independent verifier at `b6b0562`.
- **Rounds 1–4**: fusion implementation, CI-repair (vulture identities, deterministic propose id, canonical merge-back child run), stage-6 merge + worksurface parity + crash recovery, develop-sync resolution.
- **L2828 verification round** (`8bc668c`): merge-queue failures fixed; AC-5/AC-6 worksurface decision-stream composition remains unproven for that issue.
- **#2869/#2867 round** (`48254f8d`): M3-E workshop packs, payload_model fail-closed KeyError fix, pack-listing pin 8→12, inventory notes +8/+2.
