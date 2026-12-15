## What I tried
- Froze the repair to #2810 at `be4f66fa310c`; verified `330ca84812cf` is an ancestor and the starting tree was clean. Compared the dispatched issue body and Gate C check SHAs with this candidate.
- Inspected the proposed voice ADR, production transport and controls, adjacent transport tests, Gate C workflow and driver logs (`18a16d60ee084da4a0322e35010e7940/check-{0..4}.log`). Ran the exact vulture scan, frontend transport suite, and Gate C proof-entrypoint help. Checked Gate C port availability before any stack operation.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1195 reviewed identities → 1195 findings, zero unclassified/never-allowlist. No ledger change warranted.
- From `packages/hive-conductor/frontend`, `node --test tests/voice-live-transport.test.mjs`: 7 passed. These drive the shipped sender and playback interruption through simulated browser I/O. Driver logs: dependency check, Ruff lint/format, 66 backend tests passed; 5591 suite identities matched inventory. No new tests or inventory change.
- `uv run python scripts/prove-installed-workspace.py --help` succeeded. No reported Gate C failure for this SHA in the supplied snapshot; completed checks at other SHAs are not candidate evidence.

## What didn't
- Gate C was not reproduced in full: `ss -ltn` showed `127.0.0.1:8000` and `127.0.0.1:8101` already listening. Its mandatory readiness URLs would not establish ownership here. Did not tear down other workloads.
- AC1–AC3 graduation remains unverified. The transport instructs `You are a text-to-speech relay.` and cancels unsolicited generation (`voiceLiveTransport.ts:203–244`); doubles do not resolve whether the actual experience fulfills native duplex. No consented real-provider run, paired device report, or actual audio privacy trace furnished.
- AC4: the decision record says `status: Proposed`; owner review cannot be substituted by another implementation commit.

## What might work next
- Run Gate C on an isolated clean runner with unused canonical ports and retain the candidate SHA/image digest.
- Obtain owner direction on canonical readback vs native conversation without adding an execution authority. With an approved provider budget and consenting device operator, run the two-turn/barge-in/mode-switch script, paired #2809 task comparison and failure/privacy matrix. Attach redacted SHA-bound results for owner review before graduation.
