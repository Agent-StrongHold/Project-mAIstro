---
inventory-delta:
  packages/maistro-core/tests: +9
  packages/hive-conductor/backend/tests: +33
---

# 552 slice `rsi-canonical-containment`: the ADR-093 floor on the dispatch path

Implements slice 2 (P0) of [the epic #552 slice plan](../../planning/epic-552-slices.md):
an HTTP-initiated RSI run is unattended candidate execution, so the dispatch
boundary now meets ADR-093's autonomous isolation floor instead of deploying a
Tier 3 container past it. Lane `auto-552-552-rsi-canonical-containmen-2`.

## Production changes

- `packages/maistro-core/src/maistro/sandbox/detect.py` — when the Kata
  deployment profile is present but the device is not openable by this
  process, the Tier 1 probe evidences the tier the way the bubblewrap probe
  evidences Tier 3: by an actual daemon-mediated Kata spawn
  (`_probe_kata_daemon_spawn`, locally-present probe images only — never a
  pull, `--network none`, bounded timeout, `SANDBOX_KATA_PROBE_IMAGE`
  override). The guest is booted by the daemon's own runtime shim, not by
  this process, so a `which`-style answer denied boundaries the daemon can
  build.
- `packages/hive-conductor/backend/services/rsi_container_dispatch.py` —
  attestation now includes the isolation floor: `containment()` consumes the
  canonical substrate's `detect_host_capabilities` (no Conductor-owned
  selector), the strongest evidenced tier selects the daemon's OCI runtime
  (`--runtime kata` / `--runtime runsc`), and a Tier 3-only host refuses
  (`ContainmentUnavailable`) in `unavailability_reason`, `require_isolation`
  and at argv build time — before anything launches. Tier evidence is cached
  (`CONTAINMENT_CACHE_TTL_S`, the Kata probe spawns a real guest).
  `poll_reports` bounds the untrusted checkpoint channel (newest 64 files,
  256 KiB per file, non-negative shape validation).
- `packages/hive-conductor/backend/services/rsi_execution_policy.py` —
  #309's model-identifier grammar now guards the dispatch path the wrapper's
  fix did not cover: `resolve_model` / `resolve_genome_roster` load the
  canonical `maistro_rsi.model_identifiers` module **by file path**
  (maistro-rsi is deliberately not a backend dependency; the grammar module
  is stdlib-only precisely so a boundary consumer can load it alone;
  `RSI_MODEL_GRAMMAR_FILE` overrides the location) and validate at the trust
  boundary, before any launch mounts gateway credentials. A missing grammar
  refuses rather than forwards.
- `packages/hive-conductor/backend/routes/rsi.py` — the route resolves the
  two model fields through the grammar alongside `resolve_repo` /
  `resolve_test_profile` / `require_isolation`, so config carries canonical
  forms or nothing.
- `packages/hive-conductor/backend/services/rsi.py` — `_drive_cleanup`
  re-validates the model fields (in-process callers bypass the route; the
  grammar must hold wherever the values came from).

## Tests

- `packages/maistro-core/tests/sandbox/test_real_backend.py` (+9): the
  daemon-evidenced Tier 1 probe (mocked subprocess), a failed guest boot
  reading as absent-with-reason, never pulling a probe image, the
  `SANDBOX_KATA_PROBE_IMAGE` override, a LIVE receipt test that really
  boots a Kata guest through the daemon (skip without the deployment
  profile), the openable-device + daemon-reported-runtime fast path (no
  spawn probe paid for), an `image inspect` failure reading as
  absent-with-reason, a wedged guest boot (probe timeout) reading as
  absent-with-reason, and a silent daemon failure naming the exit code.
  The kvm-unopenable test was updated for the refined contract:
  with the profile absent the device note still dominates.
  The four probe-failure tests exist because the CI diff-coverage gate
  scored the probe's changed error paths at 88.1% (< 90% floor); they cover
  every exception/ternary arc `_probe_kata_daemon_spawn` added.
- `packages/hive-conductor/backend/tests/test_rsi_container_dispatch.py`
  (+12): Tier 3-only refusal at the reason, the gate, launch and the HTTP
  route; tier→runtime selection (gvisor→`runsc`, strongest-wins); the
  TTL cache; a missing canonical substrate reading as refusal-not-crash; the
  bounded checkpoint channel (flooded dir, oversized file skipped unread,
  negative counts refused, unpadded `checkpoint-cycle-100.json` numeric
  ordering, and `checkpoint-final.json`/cycle retention over non-cycle noise).
- `packages/hive-conductor/backend/tests/test_rsi_execution_containment.py`
  (+19): the #309 grammar at the boundary — quotes, substitutions, newlines,
  Unicode separators, option injection, oversized rosters, empty entries;
  canonicalization-not-echo; refusal when the grammar cannot be loaded; the
  loaded module proven to be the canonical FILE; standalone file-path loading
  when `maistro_rsi` is not installed (workspace layout, `RSI_MODEL_GRAMMAR_FILE`
  runtime image override, and missing-override refusal); route-level refusal
  and canonical forwarding.
- `packages/hive-conductor/backend/tests/test_rsi_tier2_receipt_live.py`
  (+2, new file): the LIVE containment receipt — the real `container_argv`
  flags against a real Tier 2+ guest, proving from the host that a
  candidate-planted canary cannot write the real checkout, sees no Docker
  socket, runs with zero capabilities and `NoNewPrivs`, and reaches only the
  report mount. Skips (never fakes evidence) without the deployment profile
  or the probe image.

## What this slice does not claim

- The gVisor (`runsc`) runtime path is unit-tested only; no gVisor host was
  available to receipt it live. The Kata path is receipted live (core probe
  test + the boundary receipt), including `docker run --runtime kata
  hello-world` and the canary boundary run.
- A full-loop-under-Kata receipt (runner image + live gateway) was not
  executed; the runner image build and gateway wiring remain operator /
  slice-7 re-enable evidence.
- Service restart reconciliation of dispatched containers remains the
  recorded `run-state-not-durable` activation decision; durable canonical
  run records are slice 3's #50 scope.
