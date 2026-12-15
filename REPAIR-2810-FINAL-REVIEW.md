# Issue #2810: frozen-head repair review

## Snapshot and assumptions

Only issue #2810, assigned branch/worktree, starting HEAD `9ed9130728a9f148d5308b67ca7c6e57882aad69`, base `09ad85d61ee53730151f1b757bcb3cb027c3f643`. Initial tree clean; no incoming changes to salvage. Writer role assumed from explicit repair assignment. Supplied dispatch-context.json is the frozen issue/PR snapshot; no remote refresh or mutations. Scope: existing voice implementation, adjacent tests, relevant ADRs, supplied check-0..4 logs and named repair gates. No ledger amendments without a reproduced finding.

## Checkpoint: independently reproduced results

Read supplied check-0..4 logs: sync, lint, format, focused pytest (66), backend inventory (5591) succeeded. Independently executed:

- Exact vulture CI gate: 1195 findings / 1195 reviewed identities, zero unclassified, exit 0. No amendment warranted.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 66 passed, two dependency deprecation warnings.
- `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`: 5 passed.

Read Proposed ADR-121226-9f2e in full and Accepted ADR-083026-5fab in full; inspected route boundary and shipped transport plus adjacent transport tests. One initially guessed ADR filename was not found; resolved once using the local filename glob, then read the actual file. No execution authority, authorization, ledger or tests changed.

## New architecture discrepancy requiring owner review

The issue requires native audio in/out and explicitly distinguishes chained transcription + TTS. ADR-121226-9f2e decision 2 says a chained pipeline is unrepresentable. Reachable production code instead configures the provider with `You are a text-to-speech relay` (`packages/hive-conductor/frontend/src/lib/voiceLiveTransport.ts:205–208`), cancels unsolicited native replies (:232–244), consumes completed transcription (:258–260), and speaks only the canonical assistant **text** through `speakReply` (:356–376). `VoiceLiveControls.tsx:194–197` queues final transcript for dispatch; :146–151 voices the completed text reply. This preserves canonical execution but does not establish the distinct native conversational mode requested. A realtime socket carrying PCM does not by itself prove otherwise.

This is not a scanner defect and must not be 'fixed' by bypassing canonical Run admission or silently redefining native audio. The ADR is Proposed, not an accepted override. Owner/architecture must resolve whether the deliberate transcript/text/readback design satisfies the issue or requires a canonical audio-capable adapter. Existing passing privacy/lifecycle tests cannot answer this semantic acceptance question. No speculative implementation or cosmetic claim correction was made.

## Final deterministic validation

Also independently executed, all successful: `uv run ruff check .`; `uv run ruff format --check .` (8038 files); `uv run python scripts/check_enumerations.py` (no new gaps); `uv run python scripts/check-frontend-typed-client.py` (14 raw fetch / 67 hand-typed, none new); `uv run python scripts/check-security-inventory.py` (67 cited paths / 26 rows match); `uv run python scripts/check-suite-inventory.py --suite packages/hive-conductor/backend/tests` (5591 identities, no duplicate evidence); `git diff --check` (clean). No production/test change was justified by these gates; no inventory delta is needed. Changed deliverables: this report and the required current-attempt `ATTEMPT-RETRO.md`; earlier retrospective remains preserved in starting HEAD history.

## Acceptance status

- AC1: local doubles pass; real registered provider/two hands-free turns/barge-in/text↔voice/End/authorized artifact equivalence UNVERIFIED. Native-vs-chained discrepancy above also unresolved.
- AC2: report route exists and focused backend tests pass; paired device/browser scenario measurements, placements, duplicates, corrections and actual provider usage UNVERIFIED.
- AC3: 66 backend tests and five transport tests pass for covered lifecycle/security/queued-audio cases; real-device wire privacy, revoked-membership/late-completion full matrix and zero cross-Project leakage walkthrough UNVERIFIED. Do not generalize passing doubles to full criterion.
- AC4: Proposed ADR documents privacy, rollback and outstanding comparison/ratification; owner-reviewed comparative graduation recommendation UNVERIFIED.
- Hosted Gate C: supplied label is `in_progress`, not a failed install log. Hosted completion at final SHA UNVERIFIED; no destructive compose clean-install attempted on shared environment.

Disposition: NEEDS-DEEP-REVIEW; deterministic checks do not prove graduation. Checked 1, done 0 (graduation), skipped 0 issues, errors 0 validation failures so far. Next: architecture decision on native semantics, then consented real-provider/browser evidence and owner review at final SHA. This local commit is evidence handoff, not integration approval.
