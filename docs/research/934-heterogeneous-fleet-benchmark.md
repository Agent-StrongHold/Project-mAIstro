# M8-F1 research note — benchmarking heterogeneous local + cloud model fleets behind canonical routing

Leaf: #934. Epic: #905. Initiative: #879. Sibling leaf: #935 (M8-F2, batching/KV
reuse — dispositioned in its own note).

## Hypothesis

A heterogeneous fleet that combines local/open models with hosted/provisioned
models can lower cost and improve resilience while preserving quality **if
routing respects task difficulty and provider capabilities**. The null
hypothesis the epic guards against: any cost or resilience win whose mechanism
requires coupling canonical execution to one vendor, one engine, or one
accelerator fleet.

## Canonical seam

The experiment routes through the shipped fleet seam and nothing else:

- **Selection**: `CostAwareRouter.select(task, budget, scope)`
  (`packages/maistro-core/src/maistro/providers/router.py`, ADR-038 fallback
  semantics, ADR-079 metadata) over an `InMemoryProviderRegistry` — the exact
  selection path `maistro.capabilities.model_chat` uses for governed egress.
- **Outage injection**: `InMemoryProviderRegistry.mark_unavailable` — the
  availability set is the shipped circuit-break point (ADR-038); a Binding pin
  would refuse rather than fall back (fallback cannot widen authorization,
  ADR-081226-6b46), and every policy here is the unpinned path.
- **Failover**: re-entering the same router with the attempted models excluded
  from `scope` — a per-call narrowing. The shipped router already walks
  declared `fallback_to` chains; `scope` is how a policy composes a fleet
  without opening a second selection path.
- **Cost**: `compute_cost_cents` over `ModelMetadata` (cents per 1k tokens).
- **Portability**: the fleet catalog's free-form `provider` field, plus
  `quality/model-egress.json` — the bench reads the ledger and reports zero
  new direct callers; a technique that forced a 21st module to hold an HTTP
  client for model egress would fail the seam rule outright
  (`scripts/check-model-egress.py` ratchets both ways).

Three structural facts about the seam frame the whole question (all pinned by
tests):

1. **The shipped router is provider-blind.** It filters by budget, sorts by
   `latency_p50_ms`, and walks chains; "provider" is metadata it never reads.
   Adding local entries to the registry and changing nothing else therefore
   absorbs **zero** work onto local capacity: the hosted fast tier wins every
   latency race (`mixed-shipped` ≡ `hosted-only`, exactly, in the benign
   scenario — model HHI 1.000, 100% of tasks on `gpt-3.5-turbo`). Local
   capacity is operator-opted-in, as the epic note observed; the bench makes
   that observation exact.
2. **The production call shape is capacity-blind** (#914's finding, replayed
   on the fleet question). Nothing in `RouterBudget` or the bare call shape
   reads `max_tokens`, so the shipped router sends 60k-token summarizations to
   a 4k-window model and 50.5% of the corpus ends in an observable capacity
   failure — on the *incumbent* deployment, not just on experimental ones.
3. **Fleet composition is expressible today through scope/budget/availability
   alone.** A difficulty-aware local-first candidate — easy tasks scoped to
   capacity-fitting local entries, hard classes to capable hosted tiers,
   reasoning-flagged tasks to reasoning-adequate entries, escalating on
   *observable* failures only (capacity, rate limit; never on quality, which
   is only knowable post-hoc — that is leaf #915's territory) — requires no
   new production mechanism. It is a candidate policy over the existing seam,
   not a wiring proposal.

## Method

`scripts/bench_fleet_routing.py` is the offline/replay evaluator (results in
`docs/benchmarks/fleet-routing-baseline.json`, runnable via the manual
`fleet-routing-bench.yml` workflow; deterministic, offline, blake2b seeds —
same seed, same numbers):

- **Corpus** — identical classes, bands, and hashing to
  `scripts/bench_model_routing.py` (#914): 2,400 tasks over six capability
  classes with observable features and a HIDDEN per-task difficulty only the
  outcome model sees. Keeping the corpus identical makes the two routing
  benches comparable.
- **Fleet catalog** — the provider-test fixture catalog
  (`packages/maistro-core/tests/providers/fixtures_models.py`), extended the
  way the heterogeneous question requires: `mistral-large` (a second hosted
  provider, so a single-provider outage is survivable without local capacity)
  and `local-qwen-14b` (a second, reasoning-capable local entry, so the local
  fleet has internal selection). Two hosted providers and one local host,
  declared once in the registry — the operator's fleet declaration, unchanged.
- **Outcome table** — one fixed deterministic simulator over (task, model)
  pairs built once per scenario BEFORE any policy runs, so cross-policy
  comparisons are exact. Same escalation shape as #914 (tier comfort zones,
  difficulty cliffs, reasoning/tool penalties), extended with provider
  physics: capacity failures (registry `max_tokens` arithmetic) and
  scenario-driven hosted rate limits. A 429 bills nothing but pays fast-reject
  latency. Provider pressure is keyed to a constant seed, NOT the run seed: a
  rate limit is an *observable egress condition*, so failover may react to it
  without leaking hidden outcome data — that split is what makes the leakage
  audit decidable for escalating policies.
- **Policies** — `hosted-only` (the incumbent deployment; real router scoped
  to hosted names, production call shape), `local-only` (the all-in local
  counterfactual), `mixed-shipped` (the shipped router, unconstrained, over
  the whole fleet — what an operator gets today by adding local entries),
  `mixed-local-first` (the difficulty-aware candidate above; NOT production
  code), and `oracle` (per-task utility argmax — the regret baseline and the
  leakage positive control; single-attempt, so the failover candidate may
  legitimately exceed it and its delta is reported unsigned).
- **Scenarios** — `all-available`, `local-outage` (both local entries
  circuit-broken), `hosted-outage` (anthropic down — the provider that owns
  the fleet's hosted reasoning capability), `capacity-pressure` (everything
  up; hosted attempts inside a deterministic pressure window rate-limit at
  35%; local unaffected). Pressure is a property of the scenario timeline,
  identical for every policy: the bench measures pressure *avoidance*, not
  demand relief — an honest scope limit.
- **Measured** (the issue's list, each mapped to its source):
  - *success quality* — final-attempt success rate over the shared table;
  - *cost* — `compute_cost_cents` totals, per task and per success; observable
    failures bill zero (sunk latency only), the escalation-composition rule;
  - *p50/p95 latency* — realized final-attempt latencies per policy;
  - *throughput* — a stated makespan model: local attempts serialize on one
    executor (`LOCAL_CONCURRENCY = 1`), hosted attempts run 16-wide; tasks
    and successes per second of makespan;
  - *failover behavior* — escalation rate, attempts per task, residual
    observable-failure rate, route failures, per scenario;
  - *hardware utilization* — local-executor busy fraction, hosted-fleet
    utilization, and the counted artifact "local executors needed to finish
    the local work inside the hosted makespan";
  - *operational complexity* — counted: registry entries, providers, extra
    local processes (+1 inference server), observed failure-mode classes;
  - *portability* — provider shares/HHI (movement only through the registry's
    `provider` field) plus the model-egress ledger audit (20 rows, approved
    gateway present, zero new direct callers).

## Record

All-available fleet (2,400 tasks; costs in cents; hosted-only is the baseline
per the epic's fleet-experiment contract):

| policy            | success | ¢/task | p50 ms | p95 ms | miss  | t/s   | prov. HHI |
|-------------------|--------:|-------:|-------:|-------:|------:|------:|----------:|
| hosted-only       | 0.372   | 0.0011 | 400    | 512    | 0.000 | 39.36 | 1.00      |
| local-only        | 0.490   | 0.0000 | 2500   | 3315   | 0.299 | 0.39  | 1.00      |
| mixed-shipped     | 0.372   | 0.0011 | 400    | 512    | 0.000 | 39.36 | 1.00      |
| mixed-local-first | 0.821   | 0.4243 | 2016   | 6840   | 0.372 | 0.54  | 0.41      |
| oracle            | 0.998   | 0.4073 | 613    | 1381   | 0.000 | 23.24 | 0.61      |

- **Local capacity without a policy is dead capacity.** `mixed-shipped` and
  `hosted-only` are numerically identical in every benign-scenario metric:
  the shipped latency-first selection keeps 100% of tasks on the hosted
  fast tier. The heterogeneous-fleet question is a *policy* question before
  it is a capacity question.
- **The incumbent's 37.2% success is not a price story** — 50.5% of tasks end
  in an observable capacity failure because the production call shape never
  reads `max_tokens` (fact 2). Any fleet policy that scopes by capacity beats
  it before difficulty-awareness enters.
- **Difficulty-aware local-first buys quality and provider diversity, and
  pays in hardware.** +44.9pp success over the incumbent, provider HHI
  1.00 → 0.41, at 0.42¢/task (the incumbent's bill is near-zero only because
  it mostly fails). The cost is the local host pinned at 100% busy:
  throughput falls 39.4 → 0.54 tasks/s, p95 rises to 6.8 s with a 37.2%
  deadline-miss rate, and the counted operational artifact says **89 local
  executors** are needed to finish the local share inside the hosted
  makespan. On one workstation GPU, "local-first" is a cost/resilience play,
  not a throughput play — scaling it is a hardware purchase the bench can
  count.

Degraded and pressured fleets:

| scenario / policy             | success | t/s   | failover behavior |
|-------------------------------|--------:|------:|-------------------|
| local-outage / local-only     | 0.000   | 0.000 | all 2,400 tasks route-fail; the all-in local fleet is a total-loss configuration |
| local-outage / mixed-local-first | 0.830 | 25.86 | easy work falls to the hosted stage; **zero route failures**, p95 1.1 s |
| hosted-outage / hosted-only   | 0.372   | 39.36 | unchanged — it never used the dead provider (concentration cuts both ways); the fleet-wide 200k-token window died with it, and 84 tasks now fit no remaining model |
| hosted-outage / mixed-local-first | 0.773 | 0.28 | reasoning work rides `local-qwen-14b`; local host saturates (**521 executors** to match hosted makespan); zero route failures |
| capacity-pressure / hosted-only | 0.235 | 45.71 | 430 tasks end rate-limited (residual observable failure 0.685); no defense |
| capacity-pressure / mixed-local-first | 0.722 | 0.54 | escalates on 11.4% of tasks (1.11 attempts/task); only 33 of 2,400 tasks end rate-limited (1.4%, vs 430 for the pressured incumbent); pressure avoidance converts directly to +48.7pp success |

- **Resilience is the heterogeneous fleet's cleanest win.** Under a local
  outage the mixed fleet keeps every task routed (the all-in local fleet
  route-fails everything); under a hosted-provider outage it keeps a
  reasoning-capable route (the reasoning-capable hosted entry was the one
  that died) and absorbs the window-capacity loss onto local; under hosted
  capacity pressure its escalation — which conditions only on observable
  errors — cuts the rate-limited final rate from 17.9% (430 of 2,400) to
  1.4% (33) while raising success 0.235 → 0.722 over the pressured
  incumbent.
- **Throughput is the symmetric loss.** Every scenario where the local host
  carries real work pins it at 100% busy and drops completed-tasks/sec by
  1–2 orders of magnitude against elastic hosted concurrency. The epic's
  hardware-utilization metric is the binding constraint on the hypothesis,
  and it is a hardware count, not a software fix.
- **Portability holds.** Provider concentration moves only through the
  registry's `provider` field (HHI 1.00 → 0.41 under local-first); the
  model-egress ledger is unchanged (20 rows, approved gateway present, zero
  new direct callers). The experiment required no new egress, no new
  authority, and no vendor coupling.

**Honest scope limit:** the repository records no per-task routing telemetry,
so the corpus and outcomes are simulated (the same limitation the #914 note
records). The experiment measures fleet-policy *structure* against a stated
outcome model and the shipped seam's real levers; it does not measure
production traffic. Every magnitude above is simulator-dependent; the
structural facts are not. This is why the disposition is not GRADUATE.

Executed probe record (head 3479596254, 2026-10-08):
`uv run python scripts/bench_fleet_routing.py --tasks-per-class 400 --seed
fleet-bench-v1 --scenario all --output docs/benchmarks/fleet-routing-baseline.json`
→ 4 scenarios, 5 policies each, ~7.6 s wall; `uv run pytest
tests/test_bench_fleet_routing.py -q` → 46 passed; `uv run ruff check` and
`uv run ruff format --check` clean.

Post-merge re-validation (merge head d6f36de02, 2026-10-08): after syncing
origin/develop (conformance suites, calibration research, workflow updates;
`docs/research/README.md` table conflict resolved keeping both rows), the
same probe command was re-run to a temp output and reproduced
`docs/benchmarks/fleet-routing-baseline.json` exactly (semantic diff empty);
`uv run pytest tests/test_bench_fleet_routing.py -q` → 48 passed (the two
tests added after the original probe are what the +48 inventory delta
records); `uv run ruff check .`, `uv run ruff format --check .`,
`scripts/check-suite-inventory.py`, `scripts/check-workflow-inventory.py`,
`scripts/check-ratchet-provenance.py`, `scripts/check-model-egress.py`, and
`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
--exclude '*/third_party/*'` all clean; CI's single-process battery
(`pytest tests/ packages/hive-conductor/backend/tests
packages/maistro-design/tests -q --timeout=60`) → 9,064 passed, 149 skipped.

Second develop-sync re-validation (merge head 88f459145, 2026-10-09): merged
origin/develop again (adds research leaves #923/#929/#930 and the #929
graph-pattern-reuse workflow to the same two registry rows this leaf owns;
conflicts resolved keeping both sides). The probe command re-run to a temp
output reproduced `docs/benchmarks/fleet-routing-baseline.json` exactly
(byte-identical excluding `generated_at`); `uv run pytest
tests/test_bench_fleet_routing.py -q` → 48 passed; `uv run ruff check .`
and `uv run ruff format --check .` clean; `scripts/check-suite-inventory.py`
(17 suites match), `scripts/check-workflow-inventory.py` (28 workflows
dispositioned), `scripts/check-ratchet-provenance.py`,
`scripts/check-model-egress.py` (20 rows, zero new direct callers),
`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
--exclude '*/third_party/*'` (1,323 reviewed identities match),
`scripts/check-doc-links.py`, and `scripts/check-reachability.py` all exit 0
at this merge head.

## Real-infrastructure attempt (slice `fleet-benchmark-real-infrastructure`, #2976)

This section records the slice's attempt to execute the procedure above on
real capacity, per its dispatch contract. It is written in two stages with
git-timestamped commits between them: the protocol and rubric below were
**pinned before any measured result was collected**, then the run was
executed and the outcomes recorded in the subsection that follows. Nothing in
this section changes the disposition's authority boundary: measurements are
recorded evidence, not adoption.

### Hosted capacity: unreachable (executed probes)

The lane's environment exposes exactly one model gateway: a LiteLLM proxy on
`127.0.0.1:4000` (the stack's configured `LITELLM_URL`). Executed probes,
2026-12-20:

- every upstream provider credential in the proxy's environment is empty
  (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
  `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `DEEPINFRA_API_KEY`,
  `TOGETHER_API_KEY`, `FIREWORKS_API_KEY`, `GROQ_API_KEY`, `COHERE_API_KEY`,
  `CEREBRAS_API_KEY`, `NVIDIA_API_KEY`, `XAI_API_KEY`, `SAMBANOVA_API_KEY`,
  `DEEPSEEK_API_KEY`, `COMMANDCODE_API_KEY` — all unset); the proxy itself
  is reachable and advertises a model fleet (`/v1/models` returns entries
  for gemini, anthropic, openai, openrouter, zai, qwen, commandcode);
- four real minimal completions across four providers all failed at the
  upstream auth step: `gemini/gemini-2.5-flash` → `Missing Gemini API key`;
  `anthropic/claude-3-5-haiku-20241022` → `Missing Anthropic API Key`;
  `openai/gpt-4o` → `You didn't provide an API key`;
  `openrouter/openai/gpt-4o-mini` → `No cookie auth credentials found`.

No hosted inference occurred, and none was authorized: hosted calls are a
spending action no research note can authorize (the #2121 AC3 honesty rule,
applied verbatim). The **hosted half of the fleet comparison is therefore
not measured** in this round, and no hosted number anywhere in this note may
be read as observed.

### Local capacity: real endpoint (recorded before results)

What the lane environment does have is real local capacity: an idle NVIDIA
GeForce RTX 3070 (8 192 MiB, driver 610.88 / CUDA UMD 13.3 via WSL) and a
llama.cpp CUDA build of llama.cpp (`/home/dev/build/llama.cpp/build-cuda/bin/llama-server`)
plus locally present open-weight GGUF weights. This is exactly the slice's
sanctioned shape — "Ollama or equivalent behind the OpenAI-compat seam":
`llama-server` serves the OpenAI-compatible `/v1/chat/completions` surface,
the same seam the gateway fronts for hosted providers.

**Real local fleet entries (one GPU, served one at a time):**

| alias | weights | file size | tier analog |
|---|---|---:|---|
| `local-qwen3-0.6b` | `Qwen3-0.6B-Q8_0.gguf` | 639 MB | `local-llama` (fast) |
| `local-gemma-4-e2b` | `gemma-4-E2B-it-Q5_K_M.gguf` | 3 356 MB | `local-qwen-14b` (balanced) |

Server flags (both): `-c 16384 -ngl 99 --host 127.0.0.1 --port 8901`.

**Corpus:** the bench's own deterministic generator — `make_corpus(
"fleet-bench-v1", k)` from `scripts/bench_fleet_routing.py`, first `k = 8`
task rows per class (48 tasks per model; the same seed the frozen baseline
used, so rows are exactly identified and reproducible from the committed
code). Task descriptors are rendered into class-appropriate prompts padded
with deterministic filler to the descriptor's `context_tokens` target; the
endpoint's tokenizer reports the achieved `prompt_tokens` per request, which
is what the record cites (target vs achieved is recorded). Requested
`max_tokens` = the descriptor's `expected_output_tokens`; `temperature = 0`;
Qwen3 thinking mode disabled via `chat_template_kwargs.enable_thinking=false`
so the fast tier is measured as a fast tier.

**Pre-registered rubric (pinned before the run):**

- `capacity_refusal` — the endpoint refuses the request as over-context
  (served window 16 384 < prompt + `max_tokens`). Counted per class; this is
  the real-capacity analog of the bench's `max_tokens` arithmetic.
- `delivered` — HTTP 200, `finish_reason ∈ {stop, length}`, non-empty final
  content (reasoning stripped). Everything else is `failed`.
- `in_budget` — delivered **and** total request latency ≤ the descriptor's
  `latency_budget_ms` (the corpus's own SLO; no tolerance added).
- quality floor (classification only, exact-match): each rendered
  classification prompt carries a question whose single-token answer is
  derivable from the prompt itself (pinned generator, three deterministic
  forms: parity of a stated integer, which-of-two stated integers is larger,
  yes/no keyword presence). Scored by exact string match on the stripped
  content. A 0.6–2B sanity floor, not a judge; no quality number beyond this
  rubric is claimed.

**Hardware/memory collection procedure** (the `maistro.capabilities.slots.infra`
probe surface requires a host-health API deployment (`HOST_HEALTH_URL`/
`HOST_HEALTH_TOKEN`) that no environment in this lane provides — verified
absent in the running stack's configuration — so the procedure below is the
recorded stand-in an operator executes at the host, using the same
gpu/storage/sections the `HostHealthMonitor.snapshot()` normalization
expects):

1. idle snapshot: `nvidia-smi --query-gpu=memory.used,utilization.gpu
   --format=csv,noheader` before model load;
2. loaded snapshot: same query after server startup, plus the server log's
   model/KV allocation lines;
3. under-load utilization: same query sampled after the last request of each
   class batch;
4. server counters: `GET /metrics` (llama.cpp Prometheus export) — prompt
   tokens processed, tokens predicted, KV-cache usage;
5. process RSS from `/proc/<pid>/status`.

**Outage injection** (the procedure's step 3): stop the local server mid-run
and confirm the endpoint refuses (connection refused), then restart — the
real analog of the registry availability seam. Hosted credential revocation
is not injectable without hosted credentials (nothing to revoke).

### Results (recorded 2026-12-21, after the pinned run)

**Pre-run corrections to the record above** (verified this attempt, not assumed):

- `nvidia-smi` is not on `PATH` in this WSL host; it lives at
  `/usr/lib/wsl/lib/nvidia-smi` (driver 610.88, RTX 3070, 8 192 MiB confirmed).
- `/v1/models` on the proxy returned **0 entries** in this attempt's shell (the
  record above lists a fleet); either way no upstream credential is set, so
  hosted capacity remains unmeasured.
- The GPU was **not idle**: another lane's 35B `llama-server` (`-ngl 999
  --cpu-moe`, restarted once during the window) held 7 066–7 224 MiB of the
  8 192 MiB, leaving **795–953 MiB free**, and host load average rose from 23
  to 35.7 on 20 logical CPUs (i5-13500). Neither pinned entry fits in <1 GiB
  with `-ngl 99` (0.6B Q8 ≈ 639 MB weights + ≈1.75 GiB KV at 16 384 +
  buffers), so **the pinned GPU configuration was not executable**, and no
  process of another lane was stopped to make it so.

**Runner** (new, committed): `scripts/bench_fleet_routing_real.py` executes
the pinned protocol against a real OpenAI-compat endpoint — the frozen
bench's `make_corpus("fleet-bench-v1", 8)` rows, class-appropriate prompts
padded toward `context_tokens` (`FILLER_WORDS_PER_TOKEN = 0.75`, a stated
constant; the endpoint's achieved `prompt_tokens` is recorded per row), the
pinned rubric, the four-step hardware procedure (nvidia-smi,
`/proc/<pid>/status` RSS, Prometheus `/metrics`), outage injection (stop →
probe → restart), and a cost basis of `cost_cents = 0.0` with the basis stated
(operator-owned hardware; no per-token billing; capital cost deliberately not
converted into a per-token figure). 32 tests in
`tests/test_bench_fleet_routing_real.py` pin the rubric, the derivability of
every classification answer from its own prompt text (all three forms, both
yes/no branches), the hardware parsers, and that the offline path opens no
socket (an autouse guard fails any real `urlopen`).

**Executed probes** (CPU-only `-ngl 0 -t 20 -c 16384 --jinja`, co-tenanted host):

| probe | target ctx | achieved prompt | result | server-side timing |
|---|---:|---:|---|---|
| classification-00000 (calibration, 60 s bound) | 431 | 604 | delivered, **answer correct** (`even`); 14.6 s vs SLO 2 461 ms | — |
| chat-00004 (calibration, 120 s bound) | 3 907 | — | **timed out** at 120 s, 0 tokens reported | — |
| extraction-00005 (calibration) | 16 052 | **20 031** | `capacity_refusal`: HTTP 400 "request (20031 tokens) exceeds the available context size" | — |
| pinned run, request 1 | — | 1 090 | 15 s harness bound exceeded (18.7 s total) | prompt eval 125.85 tok/s; **generation 0.10 tok/s** (10 016 ms for 2 tokens) |
| pinned run, request 2 | — | 963 | 15 s harness bound exceeded (16.7 s total) | prompt eval 148.43 tok/s; generation 0.10 tok/s |

- Achieved/target prompt ratio on the over-context probe: **1.25×** (the
  filler is word-dense for this tokenizer) — recorded, not tuned away.
- The pinned 48-row run was started through the committed runner with a
  recorded 15 s harness bound (`--request-timeout 15`) and **did not complete
  within the attempt window**: at host load 32–35.7 the server completed two
  requests before the attempt's wall-clock bound killed the runner, and the
  runner writes its report only at the end, so **no report file was written**
  (`docs/benchmarks/fleet-routing-real-infra.json` does not exist). What is
  recorded here is what the server's own log recorded. The second entry
  (`local-gemma-4-e2b`, 3 356 MB) was **not run**: it fits neither the free
  VRAM nor, at 0.1 tok/s generation, the window. Outage injection was **not
  reached** (scheduled after the `classification` batch).
- Hardware/memory evidence: the procedure is the runner's four steps; the
  idle snapshot before the run showed 795 MiB free of 8 192 MiB with
  7 224 MiB held by another lane's process. `/metrics` was not served by this
  `llama-server` build (connection closed), so KV-cache and utilization
  counters are **not** recorded for this attempt.

**What this does and does not establish** (the #2121 AC3 honesty rule):

- Measured: on a shared workstation whose GPU is fully occupied by another
  tenant and whose CPUs are ~1.6× oversubscribed, the 0.6B local fast tier
  delivers ≈125–148 tok/s prompt eval and **≈0.10 tok/s generation**; it misses
  the corpus's smallest SLO by ≈6× on its smallest task and cannot finish a
  3.9k-token task in 120 s. Under that condition the REJECT trigger's first
  clause holds exactly: the local executor's throughput ceiling dominates any
  saving.
- Not measured: the dedicated-GPU condition the protocol pinned (`-ngl 99`),
  any hosted entry (no credentials), quality beyond the single-token
  classification floor, the gemma entry, and outage behavior. No number here
  may be read as a dedicated-accelerator or hosted result.
- Structural update for the frozen bench: its `LOCAL_CONCURRENCY = 1`
  executor is a *dedicated* executor. Reality delivered two orders of
  magnitude less generation throughput under co-tenancy — a condition the
  simulator does not model and the most common one for workstation capacity.

## Threats to validity

- The outcome model is authored, not observed: tier comfort zones, the
  difficulty cliff, and the 35% pressure rate are stated modeling choices.
  What no plausible re-parameterization changes: a 4k-window model cannot
  hold a 60k-token document (arithmetic), an unavailable registry entry is
  not selected (mechanism), and a policy scoped to hosted names cannot elect
  a local model (scope is a constraint).
- Local throughput is modeled as one serial executor — the pessimistic
  corner of the hardware space. N local executors scale the local numbers
  linearly until another resource binds; the counted
  `local_executors_to_match_hosted` artifact (89–521 across scenarios) is
  the number an operator would actually act on.
- The pressure window is policy-independent by construction, so the bench
  measures pressure avoidance, not demand relief; a fleet that routes away
  from a saturating provider would also *relieve* it, and that second-order
  benefit is not counted here.
- The oracle assumes perfect per-task foreknowledge over capacity-adequate
  models; it is a ceiling, not a proposal.

## Benchmark procedure (what a real experiment must do)

1. Replay recorded Invocations — real model, tokens, cost, and duration per
   task — through this evaluator instead of the simulator
   (`InvocationUsage` already persists model/cost; per-task realized latency
   and terminal outcome capture is the missing telemetry, the same gap the
   #914 note names).
2. Pin the rubric/eval corpus BEFORE the run; score quality from terminal
   `RunStatus` + `RunEvalScore`, never from the serving path's own judgment.
3. Run the four scenarios against a real gateway with a real local engine
   (Ollama rides the OpenAI-compatible seam today); inject outages by
   stopping the local host and revoking a provider credential — the same two
   injection points the registry availability set models.
4. Report per-model-entry cost/latency/success (never gateway aggregates),
   failover counts from the resilience classifier's categories, and
   accelerator utilization collected via the `maistro.capabilities.slots.infra`
   probe surface with the collection procedure recorded in the leaf.
5. Update this disposition. Any GRADUATE routes to the model-routing owner
   and must accept or explicitly waive ADR-079 first (it is still Proposed
   while `CostAwareRouter` ships as its implementation).

## Trust boundary

Every policy here is evidence, not authority: the harness reads no Goal,
writes no Run/Invocation, makes no routing decision, and opens no egress —
`quality/model-egress.json` is read to prove the last point, not written.
Escalation conditions only on egress-observable failures; hidden outcome
data never reaches a decision (the leakage audit is a test-pinned gate, with
the oracle as its positive control). A fleet policy that survives a real
experiment reaches production only as a change to the canonical routing seam
owned by the routing owner (epic exit), subject to ADR-038 fallback
semantics and the Binding-pin refusal rule; this bench never becomes a
second selection path, and its outputs are frozen measurements, not actions.

## Disposition

**WATCH.** The structural case is real and verified in code: fleet
composition is expressible through the shipped seam's existing levers; the
shipped router absorbs zero local work without a policy; the incumbent's
quality floor is a capacity-blindness artifact; and the difficulty-aware
candidate dominates on success, cost-at-quality, failover, and provider
diversity across all three disruption scenarios. But no real fleet experiment
exists — outcomes are simulated and no accelerator was measured — so the
hypothesis is unevidenced on MAIstro workloads. Move to **INCUBATE** when a
replayed-Invocation run (procedure above) on representative workloads
confirms a material cost or resilience gain at a fixed quality budget, with
hardware-utilization numbers collected on real infrastructure. **REJECT** if
real runs show the local executor's throughput ceiling dominating the savings
at realistic fleet sizes, or if failover behavior under real gateway outages
diverges from the availability-seam model. No adoption is authorized by this
note; the epic's seam rule is both the thing tested and the boundary the
result must respect.

**Attempt record (slice `fleet-benchmark-real-infrastructure`, 2026-12-21):**
the pinned run's trigger outcome is **REJECT-clause-1 fired for the
shared-workstation condition** (throughput ceiling dominates: ≈0.10 tok/s
generation under co-tenancy) and **INCUBATE not reached** — the
cost/resilience-at-fixed-quality gain is unmeasured because hosted capacity
was unreachable and the dedicated-accelerator condition never became
available. The disposition therefore stays **WATCH**, now with a named
condition: *local-first is REJECT on a co-tenanted workstation; it is
UNEVIDENCED on a dedicated accelerator.* A future attempt that obtains an
idle GPU runs the committed runner unchanged (`--entry` with `-ngl 99`, no
`--request-timeout` reduction) and fills the Results section from
`docs/benchmarks/fleet-routing-real-infra.json`. **No adoption is
recommended**, so nothing routes to the routing owner this round. **ADR-079
(Proposed) does not block this record**: the slice ships a measurement tool
and a disposition — no routing change, no registry/metadata change, no
`CostAwareRouter` behavior change — and the ADR gates *adoption*, which this
note explicitly does not propose. Were a future run to propose INCUBATE, ADR-079
must be accepted (or waived with recorded rationale) *first*, per procedure
step 5 above.
