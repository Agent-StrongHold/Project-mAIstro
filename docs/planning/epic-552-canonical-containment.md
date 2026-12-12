# Epic #552 — canonical containment (slice `rsi-canonical-containment`, slice 2)

Status: **implemented at lane head `c1ebe17811a90545f90de14710878cd3246d88a4`
(+ slice-2 commits) — owner-reviewable record, no GitHub mutation.** Companion
to [the slice plan](epic-552-slices.md) (slice 2 of 7, P0) and to
[the child reconciliation](epic-552-child-reconciliation.md) (slice 1).
Children covered: **#305, #308, #309, #509**.

## The reconciliation the slice plan named

The slice plan's observed starting point stands confirmed and is now repaired:

> `services/rsi_execution_policy.py` delegates availability to the Docker
> backend; `services/rsi_container_dispatch.py` expressly deploys Tier 3
> despite ADR-093.

Before this slice, the dispatch launched its hardened container on whatever
runtime the daemon defaulted to — `runc`, Tier 3, which ADR-093 itself calls
"a guardrail against accidents and prompt-injection mistakes, not a security
boundary" — while the attestation answered only "CLI, daemon, image". An
attestation that answers a narrower question than the one being asked reads
as containment to every caller.

The repair consumes the **canonical substrate** rather than adding a
Conductor-owned selector:

- `maistro.sandbox.detect_host_capabilities` is the single evidence source
  for what the host can provide. One gap in it was repaired as part of this
  slice: when the Kata deployment profile (kata-runtime + docker + a Kata
  runtime registered with the daemon) is present but `/dev/kvm` is not
  openable by the Conductor process, the probe now evidences Tier 1 by an
  **actual daemon-mediated Kata spawn** (`_probe_kata_daemon_spawn` in
  `detect.py`) — the guest is booted by the daemon's own runtime shim, not
  by this process, so a `which`-style answer was denying boundaries the
  daemon can build. The probe never pulls images, runs with `--network
  none`, and is bounded.
- `rsi_container_dispatch.containment()` maps the strongest evidenced tier to
  the daemon's OCI runtime — `vm` → `--runtime kata` (the runtime the
  canonical `KataSandboxBackend` launches under), `gvisor` → `--runtime
  runsc` (the reference ladder's spelling) — and caches the answer briefly
  (`CONTAINMENT_CACHE_TTL_S`; the Kata probe boots a real guest).
- A Tier 3-only host refuses at every layer: `unavailability_reason()` names
  "the isolation floor is not met", `require_isolation()` raises the policy
  error (HTTP 400, kind-only), `container_argv()` raises
  `ContainmentUnavailable` before any launch, and the route refuses before
  dispatch. There is no operator override, because the floor is ADR-093's,
  not a deployment preference; the Tier 3 path that remains supported is the
  operator-invoked wrapper (`tools/run_rsi_isolated.sh`) outside the
  Conductor, unchanged.

## Ephemeral least-privilege gateway access (documented contract)

The runner container is the only place candidate-authored code executes, and
its model traffic must reach the deployment's LiteLLM gateway without
reaching anything else:

- **What crosses the boundary.** Only the four gateway URL variables
  (`LITELLM_URL`, `LITELLM_BASE_URL`, `LITELLM_PROXY_URL`, `LITELLM_API_BASE`)
  and the credential variables this process actually holds
  (`LITELLM_MASTER_KEY`, `LITELLM_PROXY_KEY`, `LITELLM_API_KEY` — only those
  set, deduplicated). No other environment variable of the Conductor process
  crosses; the loop's own `_SAFE_ENV` curation is what keeps credentials out
  of candidate subprocesses inside the container.
- **How long it lives.** The credential grant is ephemeral by construction:
  it exists as env entries on one `docker run` invocation and dies with the
  `--rm` container. Nothing is written to disk, no image layer, no build
  cache, no mount carries it (`_gateway_credentials` in
  `rsi_container_dispatch.py`).
- **Scope.** The key authorizes gateway completions only — the same key the
  wrapper's mounted `.env` carries, for the same endpoint. It is not a host
  credential, not a database credential, and the guest provably sees no
  host Docker/containerd socket (live receipt below).
- **Transport.** `http://maistro-litellm` is the gateway's service name on
  the stack's private compose bridge network — container to container, never
  off the host; deployments override the URL and its scheme via
  `rsi_gateway_url`.
- **Least privilege beyond credentials.** The container runs with
  `--cap-drop=ALL`, `no-new-privileges`, `--user` of the Conductor process,
  memory/cpu/pids ceilings, a READ-ONLY mount of the authorized checkout, and
  (since this slice) the Tier 2+ runtime the canonical substrate evidenced.

## Model identifiers cross validated, before credentials mount (#309)

#309's grammar existed for the wrapper path only; the dispatch path
forwarded `model` and `genome_models` from the request body into the launch
argv with no grammar at all. Both now resolve through
`rsi_execution_policy.resolve_model` / `resolve_genome_roster`, which load
the canonical `maistro_rsi.model_identifiers` module **by file path**
(maistro-rsi is deliberately not a backend dependency; the grammar module is
stdlib-only precisely so a boundary consumer can load it alone;
`RSI_MODEL_GRAMMAR_FILE` overrides the location) and validate at the route —
before any launch mounts gateway credentials. A grammar that cannot be
loaded refuses rather than forwards. The service re-validates for in-process
callers, and the RSI confinement pin
(`test_non_production_reachability.py`) was extended to name the policy file
as a confined surface with the narrower-than-an-import justification.

## The checkpoint channel is bounded untrusted input

`poll_reports` parses files the container wrote — the one channel a
contained-but-curious candidate can use to feed this process data. It now
scans only the newest `MAX_CHECKPOINTS_SCANNED` (64) checkpoints, skips
files over `MAX_CHECKPOINT_BYTES` (256 KiB) unread, and refuses negative
counts, so the container's filesystem cannot become this process's memory
budget.

## Cancellation, failure, and restart

- Cancellation stops the container (bounded `docker stop`, reaped by the
  monitor), including the race where the stop arrives while the launch is
  still in flight (existing tests retained and green).
- A container that exits non-zero — or one the backend loses entirely —
  leaves the run `errored`, never `running` forever (existing tests retained
  and green).
- Service restart reconciliation remains the **recorded
  `run-state-not-durable` activation decision**: run records are in-memory,
  and a container from a previous process life is visible only to Docker.
  Durable canonical run records that would make restart reconciliation exact
  are slice 3's #50 scope; this slice does not paper over the gap.

## #305 / #308 / #509 status

- **#305** — the server-held policy is intact and extended: authorized
  roots (realpath + startswith), named profiles as argv with shell rejection,
  caller-named output directories refused, fail-closed defaults. No new gap
  found; the exploit regression tests all pass unchanged.
- **#308** — the root `.dockerignore` + `Dockerfile.rsi-runner.dockerignore`
  parity gate (`scripts/check-build-context.py`) and the CI canary-image
  gate (ci.yml builds the real runner from a context carrying canary secrets
  and proves absence from filesystem/history/layers) predate this slice and
  are unchanged; the image-content policy remains a required CI gate.
- **#509** — the dispatch model is intact; this slice hardens the boundary
  it launches (runtime floor, bounded reports, validated model fields).

## Live receipts from this lane (not CI: this workstation)

- `docker run --rm --runtime kata hello-world` — the daemon genuinely boots
  Kata guests here (exit 0).
- `maistro.sandbox.detect._probe_kata_daemon_spawn` LIVE test — real probe,
  real spawn (`test_a_real_daemon_mediated_kata_spawn_evidences_the_tier`,
  7s wall).
- The Tier 2+ boundary receipt (`test_rsi_tier2_receipt_live.py`): the REAL
  `container_argv` flag set (`--runtime kata` from the canonical evidence,
  `--cap-drop=ALL`, `no-new-privileges`, `--user`, ceilings, `:ro` source
  mount, report mount) against a real Kata guest; the canary's write to the
  checkout FAILED (read-only enforced), it saw no Docker/containerd socket,
  ran with `CapEff: 0000000000000000` and `NoNewPrivs: 1`, and the only host
  surface it reached was the report mount.

## Explicitly UNVERIFIED here

- The **gVisor (`runsc`) runtime path**: unit-tested (tier→runtime mapping),
  not receipted live — no gVisor host was available.
- A **full-loop-under-Kata receipt** (runner image built from
  `Dockerfile.rsi-runner` plus a live gateway, executing the whole loop in
  the guest): not executed; that is re-enable evidence (slice 7), and the
  boundary receipt above already proves the containment surface the loop
  would run behind.
- The **CI canary image build** (#308) runs in CI's Docker-enabled job, not
  on this workstation; the gate's presence is verified, its green status is
  CI's to produce.
