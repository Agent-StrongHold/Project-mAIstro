# ATTEMPT-RETRO — epic #552 lane `rsi-canonical-containment` (slice 2, L552)

## What I tried
- Started at `c1ebe17811a` (slice-1 head, clean tree). No `check-*.log` files
  existed in the job directory (5th consecutive round) — ran all deterministic
  validation myself.
- Read the full slice plan (`docs/planning/epic-552-slices.md`) and confirmed
  the named reconciliation target: the dispatch **deployed Tier 3 despite
  ADR-093**. Implemented slice 2 (`rsi-canonical-containment`, children
  #305/#308/#309/#509).
- Probed the host honestly: `/dev/kvm` unopenable by uid 1000, no runsc, bwrap
  EAGAIN — but `kata-runtime` + docker daemon **with a registered Kata runtime
  genuinely boots guests** (`docker run --runtime kata hello-world` exit 0).
- `packages/maistro-core/src/maistro/sandbox/detect.py`: `_probe_vm` now
  evidences Tier 1 via a real daemon-mediated Kata spawn when the static
  profile is present but the device is unopenable by this process
  (`_probe_kata_daemon_spawn`; no image pulls, `--network none`, bounded).
- `rsi_container_dispatch.py`: `containment()` consumes the canonical probe,
  strongest tier → `--runtime kata|runsc`, Tier 3-only refuses at
  reason/gate/argv/launch/route (TTL-cached); `poll_reports` bounds the
  untrusted checkpoint channel (64 files, 256 KiB, non-negative).
- `rsi_execution_policy.py` + route + service: #309 grammar
  (`resolve_model`/`resolve_genome_roster`) loads canonical
  `maistro_rsi.model_identifiers` BY FILE PATH and validates at the trust
  boundary before credentials mount; service re-validates for in-process
  callers; missing grammar refuses.
- Updated the RSI confinement pin allowlist (`test_non_production_reachability.py`)
  for the policy file with the narrower-than-an-import justification.
- Tests: +5 core detect, +10 dispatch (floor/runtime/cache/bounds),
  +18 containment (grammar boundary), +2 LIVE receipt
  (`test_rsi_tier2_receipt_live.py`: real argv flags vs a real Kata guest —
  checkout write refused, no sockets, CapEff 0, NoNewPrivs 1, only report
  mount reachable); inventory note `552-rsi-canonical-containment.md` (+5/+30
  recorded via `--update --note`); new doc
  `docs/planning/epic-552-canonical-containment.md` (reconciliation + gateway
  access contract + UNVERIFIED list).

## What worked
- Real Tier 2+ receipts on this workstation: canonical probe test
  (`test_a_real_daemon_mediated_kata_spawn_evidences_the_tier`, 7 s real boot)
  and the boundary receipt (2 passed). Full battery green: 404 passed / 7
  pre-existing skips across the RSI+containment+receipt suites;
  maistro-rsi package 1902 passed; core sandbox 253 passed.
- Gates (CI-exact where known): ruff check/format clean (7947 files);
  vulture CI-exact 1196→1196; radon 124→124 (after restructuring `_probe_vm`
  to drop back under C); suite-inventory matches for core/rsi/backend;
  promotion-surface, reachability (1613/75), public-routes (11/11),
  route-permissions (43/0), doc-links (0 broken), backlog (167), build-context
  (60 rules/27 secrets), merge-markers clean; mypy clean on detect.py (the
  only maistro-core file touched).

## What didn't
- First `_probe_vm` restructure scored C(11) — radon gate refused it
  ("Land a grant keyed as '<qualified-block>@<new-complexity>' first");
  no-ledger-edit rule meant I split `_kata_runtime_evidence` out instead
  (B-grade, 124→124). Two test bugs of my own fixed en route (roster literal
  had 32 not 33 entries; PosixPath `__file__` needs `str()`).
- `test_rsi_tier2_receipt_live` first failed because the production argv is
  `--detach` (rc 0 = started, not finished); receipt now drops `--detach` and
  waits for the guest's real exit code.
- The pin test correctly caught the policy file reaching `maistro_rsi` —
  resolved by extending the confined set with justification, not by hiding
  the reference.
- mypy on hive-conductor backend files shows 16 pre-existing errors (files
  not in the AGENTS.md mypy target list); 2 new `no-any-return` were fixed.

## What might work next
- Slice 3 (`rsi-canonical-work-consumer`, #50): needs verified canonical
  Invocation/Event seams + M3 work-source contracts; the durable-run-record
  gap this slice documents (restart sees containers only via Docker label
  `maistro.rsi.run-id`) is its entry point.
- gVisor path: a `runsc` host would let the same receipt run with
  `--runtime runsc`; unit coverage already pins the mapping.
- Full-loop-under-Kata receipt (build `maistro-rsi-runner:latest`, live
  gateway) remains slice-7 re-enable evidence.
