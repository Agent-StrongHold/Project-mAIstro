# Issue #2810 repair snapshot

- Scope frozen: issue #2810; assigned HEAD a80d4599c7aaf989d4597da26af64103278e685d; supplied base 2d35c37280b87e0def8cc9729770f84c404cebfb. No remote enumeration or GitHub mutations.
- Initial state: in-progress merge with exactly that base; conflicts in ATTEMPT-RETRO.md, quality/reachability-baseline.json, quality/stale-baseline-inventory.json; staged wallet changes belong to the supplied merge, not this repair.
- Preserved incoming state outside worktree: ../incoming-2810.patch, ../incoming-2810-index.patch, ../incoming-2810-status.txt. Original retro remains preserved in index stages and patch.
- Driver logs inspected: check-0 dependency sync succeeds; check-1 ruff succeeds; check-2 formatting succeeds; check-3 focused tests 66 passed; check-4 backend inventory 5591 matches. These do not prove real-provider acceptance or Gate C.
- Assumption: resolving supplied develop merge is in scope under explicit dispatch instruction; no new ledger debt/grants may be introduced.

## Merge resolution checkpoint

- Full real `capture-baseline-provenance.py --mode capture` then `--mode verify` both succeed. Combined tree has 1631 production modules. No unreachable identity was added/removed; only count and corresponding provenance digest change. All three provenance rows retained; no grants or new ledger debt.
- Compared quality numstat against exact supplied base: reachability 1/1, stale inventory 1/1, existing shipped-surface truth 60/0 only. Wallet merge changes preserved.
- Read voice ADR (Proposed), routes, transport and fake-provider fixture. Accepted ADR-083026-5fab confirms Run-based at-most-once persistence; no runtime/authority change made. An initially guessed ADR filename returned ENOENT; resolved actual filename once and read it.
- Production transport cancels autonomous provider replies and reads canonical assistant text. Therefore mocked native-provider tests must not be represented as proof of native conversational graduation; owner decision and real wire compatibility remain required.

## First-hand validation checkpoint

All executed successfully: exact requested vulture scan (1195 reviewed/1195 findings; zero unclassified, so no vulture amendment warranted); ruff check; ruff format (8052 files); enumerations (no new gaps); typed-client (14 fetch/67 types, none new); security inventory (67 paths/26 rows match); voice/CSP pytest (66 passed); Node transport (7 passed). No new tests authored, so no new inventory delta required; incoming wallet note retained.

Read Gate C workflow: canonical ports 8000/8101 and destructive `docker compose down -v --remove-orphans` are required. First-hand preflight passed (proof files and CLI help). `ss` shows both ports occupied; Docker inspect reports canonical named engine belongs to `maistro-staging`, working directory `/home/dev/Git/wt/staging-maistro`. Full smoke skipped rather than disrupting another lane. Hosted completion UNVERIFIED.

One validation invocation failed: `uv run python scripts/check-stale-baselines.py` exited 2, `error: the following arguments are required: --inventory`; subsequent commands in that set-e batch did not run. Corrected to exact workflow argv at quality.yml:2045; rerun passed (3 artifacts). Reachability gate passed; root HTTP-client/surface tests 52 passed; incoming wallet balance/conformance tests 41 passed; backend suite inventory 5591 matched; exact vulture rerun passed (1195/1195).

## Acceptance and disposition

| Criterion | Executed evidence | Remaining requirement |
| --- | --- | --- |
| AC1 | 66 voice/CSP tests and 7 transport tests exercise fake-provider routes and canonical readback/cancellation. Production transport explicitly cancels autonomous provider output (voiceLiveTransport.ts:229–244). | Real registered provider two hands-free turns, natural barge-in, text↔voice, End and matching authorized artifacts: UNVERIFIED. |
| AC2 | Passing backend report tests. Transport latency test confirms local playback-stop measurement, not end-to-end interruption latency. | Paired #2809 task reports, device/browser versions, usage and failure distributions: UNVERIFIED. |
| AC3 | Passing lifecycle/security tests and seven transport tests cover mute queued-frame gating, late capture cleanup and headset loss. | Real-browser wire-level privacy and full revoked-membership/late-completion failure walkthrough: UNVERIFIED. |
| AC4 | Proposed ADR evidence table (ADR-121226-9f2e:112–135) documents privacy, cost, rollback and gaps. | Owner-reviewed comparative graduation recommendation/ratification: UNVERIFIED. |

Gate C completion UNVERIFIED; this environment cannot safely reproduce canonical clean install on occupied ports/shared named containers. No guessed product fix, no vulture ledger change, no provider calls, no new tests or inventory additions. Incoming wallet test/note changes are retained as part of the requested develop merge, not new scope. Changed repair files: generated reachability count/provenance merge resolutions, ATTEMPT-RETRO.md and this report. All other staged files were supplied develop changes.

Snapshot outcome: checked 1; done 0 (graduation); skipped 1 (unsafe local Gate C); errors 0 remaining deterministic failures. Next: isolated Gate C runner and consented owner acceptance artifacts at the committed candidate SHA. Verdict BLOCKED, not integration approval.
