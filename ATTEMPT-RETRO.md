# Attempt retro — lane L2724 (issue #2724), develop-sync completion round merging origin/develop 45850601b4

## What I tried
- Inherited a worktree mid-merge: `MERGE_HEAD` = origin/develop tip `45850601b46e9` (#2821 strict shipped-surface ratchet + #2835 decision stream), 22 paths auto-staged, single unmerged path `ATTEMPT-RETRO.md` carrying a prior attempt's half-erased resolution (HEAD-side content deleted, conflict markers left). Salvaged per campaign rules: nothing discarded.
- Resolved `ATTEMPT-RETRO.md` per branch precedent (merge `afa7e248c7`): this lane's #2724 retro primary, the incoming L2828 retro as a labeled historical appendix; committed the merge.
- Re-ran the focused battery at the merged head with CI's exact arguments: `uv run ruff check .`, `uv run ruff format --check .`, the exact-debt-ledger steps (`scripts/check-ratchet-provenance.py`, `scripts/check-shipped-surface-truth.py`, `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`), `scripts/check-suite-inventory.py`, and the #2724 certification preflight/gate.
- Re-ran the #2724 acceptance tests affected by the incoming develop changes: certification + production vectors + canonical settlement + interactions gateway pack, the fleet_comms suite (develop added decision_stream/decision_store), the touched root gate tests (shipped-surface truth, CI vulture ownership), and the HITL regression subset.
- Caught and corrected a verifier trap: exit codes first captured after a `| tail` pipe measured tail's exit; re-ran the whole battery with redirect + direct `$?`/`PIPESTATUS`. Also confirmed vulture findings reported when scanning `fleet_comms/decision_stream.py` in isolation vanish in the full-package scan the gate actually performs, so `1196=1196` is a real full-tree result.

## What worked
- Merge completed with zero content loss; conflicted file combined, tree clean after the merge commit.
- Focused battery green at merged tree, CI-exact argv, correctly captured exits: ruff check 0 + format --check 0 (8079 files); `check-ratchet-provenance.py` 0 (56 quality JSON consumers); `check-shipped-surface-truth.py --require-clean` 0; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 0 (1196 reviewed = 1196 findings, unclassified 0, never_allowlist 0 — no ledger amendment); `check-suite-inventory.py` 0 (21 suites).
- #2724 certification behavior unchanged by the sync: `--require-admissible` exit 0 ADMISSIBLE 9/9 certified=False; strict `--gate` exit 1 fail-closed as required for an uncertified tree; ledger honest (`exit_ready=false`, `candidate_sha=null`, `claims={}`). Pytest: #2724 pack 228 passed + 1 strict xfailed (exit 0); fleet_comms 90 passed; root shipped-surface/vulture-ownership tests 128 passed; HITL subset 90 passed, 5459 deselected.

## What didn't
- AC4 and deployed AC1/AC2/DOD remain UNVERIFIED (owner-side): ledger `docs/testing/issue-2724-certification-evidence.json` has `exit_ready=false` and `candidate_sha=null`; strict `--gate` exits 1 with certified=False — that is required fail-closed behavior, not a regression. Dispatch context contains no release-owner artifacts (green hosted CI at a candidate SHA; deployed whole-path Entra AND Google positive/negative UAT). A local lane cannot create hosted CI or deployed-provider UAT.
- AC2 scope includes policy-required exact-effect signing; the accepted Hybrid ADR requires more than OIDC MFA, so no whole-path deployed signing claim is justified by local gateway tests (loopback JWKS provider only).

## What might work next
- Release owner must supply green hosted CI at an exact candidate SHA and deployed whole-path Entra AND Google positive/negative UAT (delivered email -> verified non-member -> scoped UI -> policy-required exact-effect signing -> canonical continuation), then re-run required real-PG legs and `--gate` at that candidate.
- Do not weaken gates, amend a balanced debt ledger, or represent loopback OIDC/MFA as deployed exact-effect approval signing.

## Historical appendix — retro from origin/develop 45850601b4 (lane L2828, PR #2835 verification round)
### What I tried
- Read the full issue (#2828), dispatch context, driver check logs (check-0..4: uv sync, ruff, fleet_comms 45-subset, inventory — all pass), and the inherited NEEDS-DEEP-REVIEW block from job 4be90db99e.
- Re-proved every named merge-queue failure at this exact head with CI's exact argv: `check-durable-table-inventory.py` -> "ok: 136 durable tables" + `tests/test_check_durable_table_inventory.py` 37 passed (the `test` job failure); `check-frontend-typed-client.py` exit 0 "none new" + mypy 10-package argv "Success: no issues found in 1215 source files" (lint-and-type-check); bandit security.yml argv Medium+ 0 (SAST); suite inventory 21/21 ok / 41207 unique; ruff check + format --check clean; provenance/shipped-surface/vulture 1196/1196 all exit 0, no ledger amendment.
- Ran the fleet_comms suite (90 passed), inspected the AC-mapped tests for meaning (cross-root store echo, two real CLI subprocesses, restart replay, invalidation stamping, audit).
- Ran independent cross-process acceptance probes (`python -m maistro.fleet_comms --decision-store`): second process's contradicting decision returns already-decided with the first outcome; corrective_result carries the reason verbatim + retry-differently; a rev-4 decision stamps the rev-3 approval invalid and the rev-3 corrective says it no longer applies; audit replays with a stable decision id. Without the store, two processes still contradict (memory default process-local by design).
- Verified inventory notes (2828-decision-stream.md +14, 2828-decision-stream-durability.md +8) are honest with verification-limits sections; no test changes this round so no new note.
- Confirmed the architecture facts: zero FleetComms references in packages/hive-conductor (grep exit 1); production permission path is the HITL answer route settling the Container-selected ApprovalStore (routes/hitl.py:240); #1049 services/attention.py projects hitl/failed-run/message/optimizer/pack-promotion/discovery sources only.
- Recorded round-4 evidence in REPAIR-2828-NOTES.md; no code edits.
### What worked
- Every named CI failure from the last merge-queue evaluation is fixed at this head and reproducibly green: the durable-table retention entries (136), the bandit-clean SELECT literals, and the develop-merge cure for the typed-client ratchet.
- The "Event loop is closed" errors in the CI test log are documented pre-existing teardown noise, not failures (.github/workflows/quality.yml:114-116) — the only real assertion failure was the durable-table test, now passing.
- The AC-1..AC-4 tests are meaningful, and the durable store behaves as claimed at real process boundaries, confirmed by probes independent of the test suite.
### What didn't
- AC-5 and AC-6 remain unproven product work: no worksurface composes the stream (owner walkthrough is a human artifact the issue demands), and hive-conductor has zero FleetComms references — routes/attention.py still projects services.attention and no route reads the durable decision store. Three consecutive retros agree; not closable by CI repair from this lane.
### What might work next
- AC-6: project the decision stream into the #1049 Workspace attention — extend services/attention.py's projection (a decision-stream source_kind backed by the same durable rows) and/or extend the ApprovalStore/HITL authority with revision/reason metadata per the prior retro's sanctioned direction; never fork the authority. Prove two product surfaces (chat HITL route + one worksurface route) deciding one row.
- AC-5: add the worksurface with keyboard/screen-reader deciding paths (existing hive frontend a11y suite patterns), then obtain the owner walkthrough the issue requires.
- Re-run hosted CI on PR #2835 at this lineage: the previously failed checks (test, lint-and-type-check, coverage, SAST) should pass; docker-build/e2e integration-scope jobs remain locally unproven.
