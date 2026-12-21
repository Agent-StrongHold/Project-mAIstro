---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
---

# #2810: interruption measurement boundary

Adds one Node transport regression (outside pytest inventory) executing the
shipped TypeScript with WebSocket and Web Audio boundaries replaced. Two
queued audio sources each take a controlled 3ms to stop. A 5-second-old reply
must yield 6ms, not its age; the callback must run after both stop requests.
First speech and repeated speech without playback have no latency sample.
The regression failed before the transport fix (`undefined !== 6`) and passes
after it. Existing backend report coverage now checks that the measurement
boundary survives export and older unlabeled samples remain `unspecified`.
The browser barge-in test keeps audio queued instead of racing a 20ms buffer,
and asserts the emitted boundary label.

The measurement is **provider speech-event receipt to completion of local
Web Audio stop requests**. It excludes microphone/VAD/network delay before
the event and does not establish physical speaker silence. Neither these
fixtures nor the metric prove AC1/AC2/AC3 graduation: real-provider paired
scenarios and consented device/browser measurements are still required.
