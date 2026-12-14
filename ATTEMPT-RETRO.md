## What I tried
- Worked only on #2810 in assigned worktree at aa83d4d75cad30790fd37ea85f67a2d07a5ccb0c; starting tree clean.
- Read supplied dispatch issue body, check-0.log through check-4.log, Proposed ADR-121226-9f2e and Accepted ADR-083026-5fab; inspected routes, report, transport, controls and adjacent fake-provider tests.
- Ran exact vulture gate, focused backend/CSP pytest, Node transport tests, enumeration, typed-client, security-inventory, ruff check and format check.
- Added REPAIR-2810-CURRENT.md and rewrote this retrospective; no production/test/ledger edits without reproduced defect.

## What worked
- Exact vulture command passed: 1195 reviewed identities / 1195 findings, zero unclassified; no ledger amendment needed.
- Focused pytest: 66 passed; Node transport tests: 3 passed.
- Enumeration, typed-client and security-inventory gates passed; ruff check and format check passed (8024 files).
- Current code refutes stale findings: speech_started calls interrupt() and sends response.cancel; usage_report active count filters by caller at services/voice_live.py:658.
- Preserved canonical Run execution; no competing authority introduced. No tests changed, hence no inventory delta.

## What didn't
- AC1 remains unproved: ADR-121226-9f2e:116 says "Real-provider walkthrough still required".
- AC2 remains unproved: ADR:117 says "Paired device/browser scenario reports not yet collected."
- AC3 remains unproved: ADR:118 says "Real-browser audio-privacy verification still required."
- AC4 remains unproved: ADR:119 says "Owner ratification outstanding; recommendation cannot be self-accepted."
- First ADR lookup guessed a nonexistent filename: "ENOENT: no such file or directory"; resolved actual filename locally and read it successfully.
- Hosted Gate C supplied as "in_progress" is not a reproducible failure or completion; no remote refresh performed.

## What might work next
- Owner supplies authorized native-provider deployment and runs consented two-turn/barge-in/text↔voice/End walkthrough at final SHA, comparing canonical authorized artifacts.
- Collect paired browser/device measurements and complete outgoing-audio/failure-matrix evidence, including revoked membership and late completion.
- Owner reviews comparison with #2809 and graduation recommendation; confirm hosted Gate C at final SHA.
- Do not repeat scanner-only repair dispatch without a concrete new failure: current deterministic checks pass; missing acceptance evidence is the blocker.
