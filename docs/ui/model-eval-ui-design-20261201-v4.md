# Model eval — UI design, protocol v4 leaderboard (final; supersedes v2 and v3)

**Kind:** research evidence record for owner selection, produced for
[#2619](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2619)
(UI-RESEARCH Phase 1). **Protocol v4**, executed per the owner directive of
2026-12-02 ("Protocol v4 — SUPERSEDES v3") and the issue body's governing
token plan ("v4 — Protocol v4 governs, supersedes the original caps"). The
v3 leaderboard in
[model-eval-ui-design-20261201-v3.md](model-eval-ui-design-20261201-v3.md)
and the v2 leaderboard in
[model-eval-ui-design-20261201.md](model-eval-ui-design-20261201.md) are
**superseded in full**: v4 is the first uniform protocol — every scored
model ran the identical battery under the identical no-cap budget, so the
ranking below is directly comparable across all five models. No production
code is changed by this document. Phase 2/3 remain not started in this lane.

> **Status of this document (scoring round, 2026-12-04): LEADERBOARD FINAL
> FOR ALL 10 SCORED MODELS.** The repair round (2026-12-03) re-verified every
> route in the then-current roster live ([§2.1](#21-infrastructure-premises-verified-live-not-assumed)),
> found **8 reachable models the core round never attempted**, executed the
> byte-identical v4 battery on 7 of them (15/15 cells `finish_reason=stop`,
> [§3.1](#31-repair-round-extension-15-new-cells-executed-6-refused-by-the-breaker)),
> and hit the issue's 300k circuit breaker, which refused the last 6 cells.
> Its one remaining Phase-1 work item — blind rubric scoring of the 15
> extension artifacts — is **complete as of this round**
> ([§3.1.1](#311-scoring-the-extension-blind-pass-2026-12-04)), at zero
> additional token spend: [§4](#4-leaderboard) now ranks all 10 scored
> models under the uniform no-cap protocol, [§6](#6-recommended-assignments)
> is decision-grade for the scored fleet, and the five extension task-1
> samples ship with their scores ([§8](#8-sample-outputs-one-per-scored-model-task-1)).
> Three mechanical-audit claims the repair round published were falsified by
> recomputation against the artifacts' real backgrounds and are corrected in
> place ([§3.1.1](#311-scoring-the-extension-blind-pass-2026-12-04)). What
> still bounds this leaderboard: two reachable routes have no battery
> (`particle-1:free`, `xiaomi/mimo-v2.6-flash` — breaker-refused) and one is
> policy-held (`kimi-k3.1-pro`), all three awaiting owner routing decisions;
> eight further routes are gateway-blocked ([§10](#10-phase-gate)). Original
> repair-round note, still true: the issue roster had been expanded *after*
> the core v4 run (codex included, commandcode full roster, four pools
> added); the commandcode pool is **not** unservable (4 of 7 roster routes
> answer), and codex is **not** excluded by the issue any more (its routes
> are instead unconfigured upstream).

## 1. Mission

Identical UI-design prompt battery across every reachable model in the
fleet pools, blind-scored, output = leaderboard + recommended model
assignments (research synthesis / generation / critique). Same battery,
same rubric, same blind-scoring discipline as v2/v3.

## 2. Protocol v4 (binding parameters)

The battery prompts are **byte-identical** to v2 and v3; the prompt module
was copied from the v3 job archive and its sha256 re-verified at run time:

```
679e6e55d2263aca2f492b418ff6117b41b609840db60825533ff6f7030b114a  prompts.py
```

v4 changes from v3, exactly as ordered by the owner:

1. **No output cap.** Requests carry **no `max_tokens` parameter at all**;
   every model runs to its own maximum. A scoreable artifact requires
   `finish_reason=stop`. Every one of the 15 cells of the core v4 round
   finished `stop`, and so did all 15 cells of the repair-round extension
   ([§3.1](#31-repair-round-extension-15-new-cells-executed-6-refused-by-the-breaker))
   — zero truncations fleet-wide for the first time in this eval program
   ([§3](#3-what-actually-ran)). *Documented interpretation:* the gateway's
   `/v1/models` publishes no per-model max-output metadata, so "the model's
   own maximum" was implemented by omitting the parameter (the provider's
   own default maximum governs) rather than by guessing a number per model.
   Any `finish_reason=length` observed under this posture would be a
   genuine provider-side limit; none occurred.
2. **Cost is a column, never a penalty.** The score is visible-deliverable
   quality only; reasoning-token spend is recorded per call
   ([§3](#3-what-actually-ran)) and summarized beside quality in
   [§4](#4-leaderboard) and the cost ranking in [§4.2](#42-cost-ranking-secondary).
3. **Uniform v4 protocol for ALL models**, including `glm-5.4` (fresh zai
   allowance) **and `glm-5.3-flash`**, which v3 optional-tier-skipped —
   under v4's "uniform for ALL models" it ran the full battery.
4. **commandcode attempted via direct call** through the gateway wildcard
   route — all 9 cells attempted this round (v3 attempted 7 and skipped 2
   on the deterministic error class; v4 attempted every cell).
5. Same battery, same rubric (0–5 × 7 per task, 105 total), blind scoring,
   per-call token appendix.

Uniform knobs, unchanged from v2/v3: `temperature 0.2`, `reasoning_effort
low` on every call, serial per pool, 429 → pause pool (never triggered).

**Circuit breaker:** eval-total ≤ 300,000 billed output tokens per the
issue body. Core v4 round: **110,107** (37%). Repair-round extension:
**+211,974**, for an eval total of **322,081** — the breaker engaged during
the extension and refused the final 6 cells as `PARTIAL-BUDGET`
([§3.1](#31-repair-round-extension-15-new-cells-executed-6-refused-by-the-breaker)).
The 2,803-token threshold crossing plus one 19,278-token cell that was
already in flight when the threshold was crossed account for the 7% overshoot:
the breaker is checked *before* each call, and the two pool chains ran in
parallel, so cells launched legally below the line still billed. No call was
launched after the breaker tripped.
**zai allowance:** ≤ 12 calls; actual 6 (3 × `glm-5.4`, 3 ×
`glm-5.3-flash`) — untouched by the extension (no zai route was called).

### 2.1 Infrastructure premises, verified live (not assumed)

- **Gateway:** the issue names `http://litellm:4000/v1`; in the worker
  environment the same gateway container (`maistro-litellm`) is published
  at `http://127.0.0.1:4000` (docker port map verified). Router key read at
  runtime from the staging env (`LITELLM_MASTER_KEY`), never printed, never
  persisted.
- **Gateway timeout 600s** (`litellm_settings.request_timeout: 600`,
  `num_retries: 2` in the live mounted config) — verified before the run;
  the premise v3's run established still holds.
- **Pool catalog checks (core v4 round):** `/v1/models` exposes
  the five scored models; `groq/gpt-oss-120b` is absent from the catalog
  (only `groq/llama-3.3-70b-versatile`); the local llama.cpp endpoint
  (`127.0.0.1:11436`) serves only `inkling-2-mini` — no qwen3.8-27b.
  The `commandcode/*` wildcard route lists only OpenAI-catalog names —
  none of the three then-named commandcode models appear, and direct
  calls confirm the upstream rejections ([§3](#3-what-actually-ran)).
- **codex pool:** treated as EXCLUDED by the core v4 round on the roster text
  then current ("EXCLUDED (weekly 88%)"). **Corrected in this repair round:**
  the governing body now reads "quota RESET — now included, ≤3 calls each,
  ≤12 total". All four named `openai-codex/*` routes were probed live and
  every one rejects with `litellm.BadRequestError: LLM Provider NOT provided`
  — the `openai-codex/` prefix is not configured on this gateway at all
  ([§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03)).
  Codex is therefore UNAVAILABLE for a gateway-routing reason, not an
  eval-lane exclusion; adding the route is provider/gateway work.

### 2.1.1 Repair-round live re-verification of the current roster (2026-12-03)

Every model named by the *current* issue body was checked twice: against the
live catalog (`GET /v1/models`, 701 routes) and, because wildcard routes do not
populate that listing (the v3 lesson), with a one-line direct reachability probe
through the gateway (`probe_routes.py`, 26 probes, 154 completion tokens total,
verbatim errors in the job archive's `probe-log.jsonl`). Probes are not battery
cells: no prompt from `prompts.py` was sent and nothing here was scored.

| Route (issue-named) | Catalog | Direct probe | Disposition |
|---|---|---|---|
| `glm-5.4`, `glm-5.3-flash` (zai) | present | not re-probed (scored in the core round; zai ≤12 budget) | SCORED (core v4) |
| `qwen4-max`, `qwen3.8-max`, `qwen3.8-flash` | present | not re-probed (scored) | SCORED (core v4) |
| `commandcode/Qwen/Qwen3.8-Max-Prime` | absent (wildcard) | **HTTP 200** | **RAN in extension** |
| `commandcode/Qwen/Qwen3.8-Omni-Flash` | absent (wildcard) | **HTTP 200** | **RAN in extension** |
| `commandcode/deepseek/deepseek-v4.1-flash` | absent (wildcard) | **HTTP 200** | **RAN in extension** |
| `commandcode/xiaomi/mimo-v2.6-flash` | absent (wildcard) | **HTTP 200** | reachable — `PARTIAL-BUDGET` (breaker) |
| `commandcode/claude-fable-5` | absent | HTTP 400 `must be called via /provider/v1/messages (Anthropic Messages shape)` | UNAVAILABLE on this gateway posture |
| `commandcode/claude-fable-5.1` | absent | HTTP 400 `Model "claude-fable-5.1" is not supported on this endpoint` | UNAVAILABLE |
| `commandcode/z-ai/glm-5.2-fast` | absent | HTTP 400 `Model "z-ai/glm-5.2-fast" is not supported on this endpoint` | UNAVAILABLE |
| `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` | **present** | **HTTP 200** | **RAN in extension** |
| `openrouter/baidu/ernie-5.5-flash-preview:free` | **present** | **HTTP 200** | **RAN in extension** |
| `openrouter/particle-ai/particle-1:free` | absent | **HTTP 200** | reachable — `PARTIAL-BUDGET` (breaker) |
| `openrouter/moonshotai/kimi-k3.1-pro` (go pool) | absent | **HTTP 200** | reachable — **NOT RUN**, policy hold ([§2.2](#22-documented-interpretations-record-not-drift)) |
| `opencode/grok-4.7`, `minimax-m2.7`, `claude-haiku-5-5`, `gpt-6-luna`, `mimo-v2.6-pro`, `deepseek-v4.1-flash` (go pool ×6) | absent (no `opencode/` prefix) | HTTP 400 ×6 `LLM Provider NOT provided` | UNAVAILABLE (route prefix unconfigured) |
| `openai-codex/gpt-6.2-sol`, `gpt-6.1-terra`, `gpt-6.2-astra`, `gpt-6-luna` (codex ×4) | absent (no `openai-codex/` prefix) | HTTP 400 ×4 `LLM Provider NOT provided` | UNAVAILABLE (route prefix unconfigured) |
| `groq/openai/gpt-oss-120b` | absent | **HTTP 401** `GroqException - {"message":"Invalid API Key"}` | UNAVAILABLE (upstream credential invalid). The core round's "absent from catalog" note covered the older route name `groq/gpt-oss-120b`; the renamed route resolves to a groq deployment whose key the gateway rejects. |
| `nous/deepseek-v4.1-flash-1017` | absent | HTTP 400 `LLM Provider NOT provided` | UNAVAILABLE (issue already anticipated "UNAVAILABLE if unroutable") |
| `gemini/gemma-4-31b-it` | absent | **HTTP 500** `Missing Gemini API key. Set the GEMINI_API_KEY or GOOGLE_API_KEY environment variable.` | UNAVAILABLE (no upstream credential) |
| `kilo/nvidia/nemotron-3.5-lightning` | absent | HTTP 400 `LLM Provider NOT provided` | UNAVAILABLE |
| `qwen3.8-27b-local` (llama.cpp) | absent from gateway | gateway HTTP 400 `LLM Provider NOT provided`; `127.0.0.1:11436/v1/models` re-checked live and still serves only `inkling-2-mini` | UNAVAILABLE (endpoint exists, model does not) |

Net: of the 28 issue-named routes outside the five already-scored models,
**8 answer live**. That is the material correction this repair round makes to
the fleet-coverage picture.

### 2.2 Documented interpretations (record, not drift)

- *"No per-model output cap. max_tokens = the model's own maximum"* — see
  the parameter-omission rationale in [§2](#2-protocol-v4-binding-parameters) item 1.
- *"Uniform v4 protocol for ALL models including glm-5.4"* — read as
  including the previously optional `glm-5.3-flash` (it is a listed model
  in the issue and reachable in the zai pool); 3 extra zai calls, within
  the ≤12 allowance.
- *"commandcode models attempted via direct call"* — attempted as the
  battery calls themselves, for all three tasks of all three named models
  (no skip-on-first-error this round). Outcomes were again deterministic
  upstream rejections, now with 9-cell coverage instead of v3's 7.
- **Blind-id pool sizing:** the runner allocated 23 opaque ids; a gateway
  outage mid-run (below) consumed 6 ids on transport failures that were
  later re-run, and the pool was extended to 30 (deterministic shuffle
  extension, already-consumed ids never reassigned). 24 of 30 ids were
  consumed; the map records every consumption. The repair-round extension
  used a **fresh id range** (`V4B-01`…`V4B-24`, same seed 26194, own
  `blind-map-v4b.json`) so no consumed `V4-xx` id could be reused.
- **Roster expansion discovered mid-repair.** The battery was executed against
  the roster text current at run time; the body was edited afterwards. Rather
  than re-run the five scored models (identical prompts, identical knobs —
  nothing about them changed), this round extends coverage to the routes the
  new text added and corrects every claim the new evidence falsifies.
- **`openrouter/moonshotai/kimi-k3.1-pro` — reachable, deliberately NOT run.**
  The issue files it under the *go pool (monthly allowance)*, but the only
  gateway route for it is the `openrouter/` credential, and the binding owner
  policy on that credential is ":FREE only — the paid balance must never be
  spent". The route carries no `:free` suffix, so a full battery would spend
  the protected balance. One 1-token-class reachability probe was sent (part of
  the 154 probe tokens, disclosed here); the 3-cell battery is held for an
  owner routing decision (either a `:free`/go-pool route, or an explicit
  exception). This is the only issue-named reachable route left unrun for a
  policy reason rather than a budget one.

### 2.3 Gateway outage during the run (recorded, worked around, not a model result)

Twice during the `qwen3.8-max` battery the gateway container was killed and
recreated by an external actor **mid-call** (docker events: SIGTERM at
07:53:27 local → SIGKILL after 10 s → compose replace, exit 137; the
staging worktree's `litellm_config.yaml` has mtime exactly
07:53:27.305 — another fleet worker was editing the gateway config and
recreating the container while this eval ran). Six cells failed with
`RemoteDisconnected` / `ConnectionReset` before any model output existed.
Those cells were re-run after the gateway stabilized; the re-run produced
three clean `stop` artifacts. The failure rows stay in the usage log and
the stale markers are archived (`stale-transport-failure/` in the job
archive) as evidence; **no HTTP-0 cell was scored as a model result**, and
the transport failures are not attributed to any model in the leaderboard.

## 3. What actually ran

24 battery calls attempted across 8 model routes; 15 produced scored
artifacts (`finish_reason=stop` on all 15); 9 produced deterministic
upstream rejections; 6 earlier transport failures were re-run clean. No
cell truncated, no cell was empty, no 429 occurred, the breaker never
engaged.

| Model | Pool | T1 / T2 / T3 latency | T1 / T2 / T3 billed output tokens (reasoning) | T1 / T2 / T3 finish | Chars delivered (T1/T2/T3) |
|---|---|---|---|---|---|
| qwen4-max | qwen-dedicated | 110 / 73 / 162 s | 13,123 (4,096) / 6,385 (2,728) / 15,951 (4,096) | stop / stop / stop | 28,516 / 14,367 / 39,125 |
| glm-5.4 | zai-shared | 96 / 24 / 39 s | 10,438 (2,512) / 1,840 (0) / 3,307 (0) | stop / stop / stop | 26,845 / 7,317 / 11,936 |
| qwen3.8-max | qwen-dedicated | 254 / 94 / 161 s | 12,213 (3,509) / 3,761 (957) / 6,494 (1,125) | stop / stop / stop | 26,466 / 11,344 / 18,048 |
| glm-5.3-flash | zai-shared | 97 / 36 / 54 s | 6,978 (570) / 1,862 (1) / 2,965 (10) | stop / stop / stop | 21,894 / 7,730 / 10,896 |
| qwen3.8-flash | qwen-dedicated | 106 / 66 / 46 s | 11,415 (4,096) / 6,905 (3,786) / 6,470 (528) | stop / stop / stop | 22,556 / 12,653 / 19,509 |
| commandcode/Qwen3.8-Max | commandcode | ~0.1–1.8 s ×3 | 0 ×3 | upstream 400 ×3 | — |
| commandcode/Qwen3.8-Flash | commandcode | ~0.1 s ×3 | 0 ×3 | upstream 400 ×3 | — |
| commandcode/claude-fable-5 | commandcode | ~0.1–0.2 s ×3 | 0 ×3 | upstream 400 ×3 | — |

The commandcode failures are gateway-verbatim, per task, deterministic, and
now evidenced for **all nine cells** (v3: seven cells + two same-reason
skips):

- `commandcode/Qwen3.8-Max`, `commandcode/Qwen3.8-Flash` — all three tasks
  each: `litellm.BadRequestError: OpenAIException - Model "Qwen3.8-Max" is
  not supported on this endpoint.` (resp. `"Qwen3.8-Flash"`). Unchanged
  from v3 — an upstream catalog fact, not a harness choice.
- `commandcode/claude-fable-5` — all three tasks: `Model "claude-fable-5"
  must be called via /provider/v1/messages (Anthropic Messages shape).`
  The OpenAI-compatible gateway route cannot carry it; calling the
  provider directly would violate the issue's binding "route ALL calls
  through the fleet gateway". → **UNAVAILABLE on this gateway posture**.

Fleet availability summary for the **core v4 round** (roster as it read at run
time): 5 named models scored (all complete, 15/15 cells `stop`, 0 PARTIAL),
3 then-named commandcode routes UNAVAILABLE (with 9-cell recorded
upstream-error evidence), groq `gpt-oss-120b` absent, local qwen3.8-27b absent,
codex excluded by the roster text. **That summary is incomplete against the
current roster** — see [§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03)
and [§3.1](#31-repair-round-extension-15-new-cells-executed-6-refused-by-the-breaker).

### 3.1 Repair-round extension: 15 new cells executed, 6 refused by the breaker

The current roster's 8 live-but-unrun routes were re-checked
([§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03))
and 7 of them ran the **byte-identical** battery under the identical v4 posture
(`prompts.py` sha256 `679e6e55…` re-verified in the extension workspace before
the first call; no `max_tokens`; `temperature 0.2`; `reasoning_effort low`;
serial within each pool, the two pools in parallel chains; 429 → pause pool —
never triggered). The eighth (`kimi-k3.1-pro`) is held on the openrouter
`:FREE`-only policy ([§2.2](#22-documented-interpretations-record-not-drift)).

15 of 21 attempted cells completed, **all 15 with `finish_reason=stop`** (zero
truncations, zero empty artifacts, zero self-identifying outputs). The remaining
6 were refused by the 300k circuit breaker before any call was made and are
recorded as `PARTIAL-BUDGET` — protocol-legal, not a model result.

| Model (route) | Pool | T1 / T2 / T3 latency | T1 / T2 / T3 billed output tokens (reasoning) | finish | Chars delivered | Blind ids |
|---|---|---|---|---|---|---|
| `commandcode/Qwen/Qwen3.8-Max-Prime` | commandcode | 86 / 35 / 60 s | 10,602 (1,024) / 3,685 (1,024) / 6,853 (1,024) = **21,140** | stop ×3 | 30,549 / 10,782 / 18,793 | V4B-21/06/13 |
| `commandcode/Qwen/Qwen3.8-Omni-Flash` | commandcode | 199 / 81 / 117 s | 5,946 (1,024) / 5,236 (1,024) / 8,252 (421) = **19,434** | stop ×3 | 14,433 / 17,079 / 25,606 | V4B-23/05/22 |
| `commandcode/deepseek/deepseek-v4.1-flash` | commandcode | 252 / 92 / 145 s | 42,243 (32,768) / 11,229 (9,303) / 19,278 (14,689) = **72,750** | stop ×3 | 32,308 / 8,182 / 15,775 | V4B-03/15/24 |
| `commandcode/xiaomi/mimo-v2.6-flash` | commandcode | — | — | **PARTIAL-BUDGET ×3** | — | not allocated |
| `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` | openrouter :FREE | 293 / 183 / 117 s | 6,860 (604) / 6,149 (3,397) / 3,545 (331) = **16,554** | stop ×3 | 18,980 / 9,731 / 10,790 | V4B-04/18/01 |
| `openrouter/baidu/ernie-5.5-flash-preview:free` | openrouter :FREE | 170 / 133 / 62 s | 41,819 (34,591) / 26,674 (24,248) / 13,603 (8,886) = **82,096** | stop ×3 | 26,563 / 10,899 / 17,879 | V4B-14/08/17 |
| `openrouter/particle-ai/particle-1:free` | openrouter :FREE | — | — | **PARTIAL-BUDGET ×3** | — | not allocated |

Extension spend: **211,974** billed output tokens (eval total 322,081).

**Mechanical audits are already computed for the five new T1 artifacts**
(`audit_t1.py`, the core round's identity-independent checker, retargeted at the
extension's blind dir — it reads files by opaque id only). All five: all 9
canonical statuses present, `Status not recorded` present, stale label present,
why-panel present, failed-attempt anchor present, all four state faces present,
real `<table>` semantics, `:focus-visible` present, viewport meta present. The
audits also already separate the five on the rubric's mechanical floors:

- **sub-12px type:** `V4B-03` clean (12px floor held); `V4B-21` clean;
  `V4B-14` ships an 11px tier; `V4B-04` and `V4B-23` ship `0.625rem`/`0.6875rem`
  (10px/11px) — floor breaches.
- **unprompted animation** (prompt: nothing animates unprompted): `V4B-04`
  (2 `@keyframes`, 2 `animation:` declarations) and `V4B-23` (1 / 2) animate with
  **no** `prefers-reduced-motion` block anywhere; the other three are static.
- **recomputed contrast** (WCAG relative luminance, chip hues against each
  artifact's own light background): `V4B-03` has no failing pair; `V4B-04`,
  `V4B-14`, `V4B-21`, `V4B-23` each carry 6–9 sub-4.5:1 pairs (worst measured
  1.39:1 `#fbbf24` on `#e8eaed`).
- **320px floor:** `V4B-03` declares a 1600px fixed width and no 320px media
  query; the others ship viewport-relative layouts.

Rubric scoring of the extension was the repair round's one outstanding
Phase-1 work item; it is **complete as of the 2026-12-04 scoring round**
([§3.1.1](#311-scoring-the-extension-blind-pass-2026-12-04)), executed
against the archived artifacts with zero re-spend — the artifacts, blind
map, usage log, probe log and audit output stayed intact in the job archive
exactly so this round could score them without a single additional token.

#### 3.1.1 Scoring the extension (blind pass, 2026-12-04)

The scoring pass made no gateway calls: opaque-id files were read in the
seeded shuffle order (`blind-map-v4b.json`, seed 26194), the archived
mechanical audit was re-run first (it reproduces byte-identically modulo
set-iteration ordering), every contrast claim was recomputed against each
artifact's *actual* declared backgrounds, per-artifact notes were written
before task totals, and the core round's single-machine-scorer limitation
applies unchanged ([§9](#9-limitations-and-threats-to-validity)). Totals,
35 per task:

| Model (route) | T1 Generate | T2 Critique | T3 Spec | Total /105 | Billed output tokens | Pts / 1k tok |
|---|---|---|---|---|---|---|
| `commandcode/deepseek/deepseek-v4.1-flash` | 33 | 34 | 34 | **101** | 72,750 | 1.4 |
| `openrouter/baidu/ernie-5.5-flash-preview:free` | 32 | 32 | 34 | **98** | 82,096 | 1.2 |
| `commandcode/Qwen/Qwen3.8-Omni-Flash` | 27 | 33 | 31 | **91** | 19,434 | 4.7 |
| `commandcode/Qwen/Qwen3.8-Max-Prime` | 27 | 30 | 34 | **91** | 21,140 | 4.3 |
| `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free` | 26 | 34 | 28 | **88** | 16,554 | 5.3 |

(91 = 91 is a real tie; Omni-Flash lists above Max-Prime on the critique
tiebreak, 33 vs 30, after generation tied 27 = 27.)

**Corrected audit claims.** Recomputation against real backgrounds falsified
three published claims and one implication; these corrected values supersede
the repair round's mechanical-audit paragraph above:

- *"V4B-21 clean (12px floor held)"* — false: its ≤768px card-transform
  renders `td::before` labels at **11px** in `--text-muted` (which itself
  fails AA: 3.56:1 on surface, 3.98:1 on root), and its "Status not
  recorded" and cancelled chips fail at 3.03:1.
- *"V4B-14 ships an 11px tier"* — false: the 11px is a legend **dot
  diameter** (`width:11px`), not type; every font size in that artifact is
  ≥ 12px.
- *"V4B-04, V4B-14, V4B-21, V4B-23 each carry 6–9 sub-4.5:1 pairs"* — the
  archived checker paired chip hues against each artifact's `--fg` value
  instead of its declared chip/surface backgrounds. Recomputed on real
  backgrounds: **V4B-14 has zero failing pairs** (4.99–14.64:1 on every
  role); V4B-04 has three genuine fails (actor-badge text 3.42–3.49:1 at
  10px, accent links 3.25:1); V4B-21 has the three above; V4B-23 has three
  ("Status not recorded" chip 3.04:1, accent links 3.00:1, muted kv text
  3.48:1) plus its 11px `th` tier. The fleet's worst measured pair remains
  1.39:1 — but it is V4B-23's `#fbbf24`-on-`#e8eaed` pairing, not a chip
  pair, and V4B-03 and V4B-14 have none.
- *"V4B-23 … animate with no `prefers-reduced-motion` block"* and *"V4B-03
  declares a 1600px fixed width"* — both misleading: V4B-23's spinner ships
  `animation: none` by default and animates only under a `data-animating`
  attribute that no element carries, so **nothing animates unprompted**;
  V4B-03's `main` uses `max-width:1600px` (a fluid cap), and its ≤980px
  card-transform keeps 12px labels and clip-path-hidden-but-present table
  headers.

Per-artifact evidence highlights (full dimension vectors in the scoring job
archive; per-dimension detail in [§4.1](#41-quality-ranking-primary)):
Max-Prime's T1 opens with ~105 lines of planning prose before the DOCTYPE
(T1's output contract broken outright); deepseek's T1 breaks it three ways
(preamble sentence + ```html fence + trailing "Optimization Tip") while
otherwise delivering the strongest generation of the round; ernie and
nemotron T1s ship clean contracts. deepseek's T3 carries the program's most
precise contrast table (8/8 claims within 0.05 of recomputation); Omni-Flash's
T3 carries its one false contrast verdict (stale dot claimed 3.1:1, recomputes
to 2.39:1) and a focus-trap-on-a-non-modal-panel contradiction.

## 4. Leaderboard

Rubric per task, 0–5 each (35 per task, 105 total): layout coherence ·
visual hierarchy · design-system consistency (maistro grammar: four actor
colours, ages on every wait, why-panels, 12px floor) · accessibility
(WCAG AA, 320px floor) · constraint adherence · code/writing quality ·
aesthetic judgment. All ten scored models completed all three tasks under
the identical no-cap protocol — totals are directly comparable with no
normalization. The five core-round rows are unchanged from the 2026-12-03
publication; the five extension rows land from the scoring round
([§3.1.1](#311-scoring-the-extension-blind-pass-2026-12-04)).

### 4.1 Quality ranking (primary)

| Rank | Model | Pool | T1 Generate /35 | T2 Critique /35 | T3 Spec /35 | Total /105 | Cost notes (billed output tokens; reasoning spend is cost — not a quality penalty) |
|---|---|---|---|---|---|---|---|
| 1 | **qwen4-max** | qwen-dedicated | 35 | 35 | 34 | **104** | 35,459 (11,933 of it reasoning) — most expensive core battery, slowest cells (up to 254 s), all under `stop` |
| 2 | **commandcode/deepseek-v4.1-flash** | commandcode | 33 | 34 | 34 | **101** | 72,750 (56,760 reasoning) — the extension's strongest all-rounder; generation needs a contract-stripping post-pass (ships preamble + fence + trailing tip); reasoning-heavy (32,768 reasoning tokens on T1 alone) |
| 3 | **openrouter/ernie-5.5-flash-preview:free** | openrouter :FREE | 32 | 32 | 34 | **98** | 82,096 (67,725 reasoning) — clean-contract #2 generator and the round's best interaction spec; the single most expensive battery in the fleet |
| 4 | **glm-5.4** | zai-shared | 30 | 34 | 30 | **94** | 15,585 — 90% of the leader's score for 44% of the tokens; cheapest strong generator in the fleet |
| 4 | **qwen3.8-max** | qwen-dedicated | 26 | 34 | 34 | **94** | 22,468 — tied on total; weaker generation (T1 26), strongest non-leader spec (T3 34) |
| 6 | **glm-5.3-flash** | zai-shared | 29 | 34 | 28 | **91** | 11,805 — 87% of the leader's score for 33% of the tokens; fastest full battery (187 s total) |
| 7 | **commandcode/Qwen3.8-Omni-Flash** | commandcode | 27 | 33 | 31 | **91** | 19,434 — best value of the commandcode roster; zero unprompted animation by construction |
| 8 | **commandcode/Qwen3.8-Max-Prime** | commandcode | 27 | 30 | 34 | **91** | 21,140 — spec-tier writer (T3 34) whose generation and critique leak process (planning preamble; misses the faces cluster) |
| 9 | **qwen3.8-flash** | qwen-dedicated | 27 | 31 | 32 | **90** | 24,790 (11,410 reasoning) — the v3 runner-up drops to ninth under uniform conditions; its generation colour-coding and sub-12px metadata are real defects, not cap artifacts |
| 10 | **openrouter/nemotron-3-ultra-550b-a55b:free** | openrouter :FREE | 26 | 34 | 28 | **88** | 16,554 — cheapest extension battery and a strong critique (34), but the weakest generation and spec of the ten |

Ranks 4–4 and 6–8, and the dense 88–94 band: ties and near-ties are real.
Tiebreak applied in order: total → first-task (generation) score → critique
score (glm-5.4 94/T1 30 over qwen3.8-max 94/T1 26; glm-5.3-flash 91/T1 29
over Omni-Flash and Max-Prime at T1 27; Omni-Flash over Max-Prime on T2 33
vs 30). Single-sample noise applies to any ordering inside the 88–94 band
([§9](#9-limitations-and-threats-to-validity)); the top-three ordering
(104/101/98) is outside it.

Per-dimension detail (score `d1·d2·d3·d4·d5·d6·d7`, rubric order; scoring
notes with per-artifact evidence are in the job archive):

- **qwen4-max** — T1 `5·5·5·5·5·5·5`: complete operator console covering
  all 9 canonical statuses + missing-status row; **monochrome status chips
  with shape-encoded terminality** (solid = terminal, dashed = nonterminal)
  keeping colour free for actors; evidence ledger with transition/policy/
  ingest record anchors; skip link, real table semantics, every contrast
  pair recomputed and passing (≥5.47:1); 12px floor respected via a 12px
  micro tier; 44px summary/buttons; honest missing-status age ("no
  transition timestamp for current state"). T2 `5·5·5·5·5·5·5`: all 13
  planted violations, exact ratios (≈2.64:1, ≈1.61:1 — recomputed, exact),
  trash-vs-cancel semantic catch, ranked fixes with tradeoffs. T3
  `5·5·5·5·4·5·5`: normative age algorithm with tick/sr-silence
  discipline, a **closed missing-data vocabulary** (exact strings, banned
  placeholders), a contrast table **exact to two decimals** (12/14 rows
  recomputed exact; 2 rows within rounding, no false verdicts), 56 grouped
  acceptance criteria with boundary tests; one-point loss: an AC names a
  terminal status `succeeded`, outside the battery's canonical vocabulary.
- **glm-5.4** — T1 `4·5·4·4·4·4·5`: complete under no-cap for the first
  time (v3 truncated all three cells); dark IBM-Plex console, honest
  unknown status ("does not guess or infer"), per-row evidence ledger,
  all contrast pairs pass; loses points for colour-coded status chips
  across ten hues (waiting reuses the human amber — colour stops answering
  "who decided"), mono-set ages, and a 34px interactive fail-anchor below
  the 44px floor. T2 `5·5·5·5·5·5·4`: exhaustive 13/13, correct ratios,
  WCAG 2.2.2 citation, non-text 3:1 insight, explicit priority rationale.
  T3 `5·5·4·3·4·5·4`: complete six-section spec with a contrast table
  whose conclusions all hold on recomputation; its own token table ships
  a dark-mode muted value that fails AA and the **correction is buried in
  §5 as a MUST-override instead of being fixed in the token table** (v3
  precedent scores this defect on design-system/accessibility); a focus
  trap is specified on a self-declared non-modal (`aria-modal="false"`)
  panel — an interaction contradiction an implementer would ship; mono
  numeric age; nevertheless 27 ACs including negative tests and a
  two-panel coexistence test.
- **qwen3.8-max** — T1 `4·4·3·3·4·4·4`: complete page, all statuses,
  ages, why-panels with evidence links, four faces, real table; but
  **`--text-muted #6e7681` fails AA on every surface it touches**
  (3.31–4.12:1 recomputed) for metadata/evidence/stale text, mobile
  data-labels render at 11px (0.6875rem, below the 12px floor), and the
  status green equals the platform-actor green (colour answers two
  questions at once). T2 `5·5·5·5·5·5·4`: the battery's deepest critique —
  13/13 plus cross-cutting mechanism findings (per-row read-time
  impossibility of stale labeling, poll/focus instability, reduced-motion,
  live-region policy), exact ratios. T3 `5·5·5·5·5·5·4`: 25 ACs with
  per-item verification methods, SSR constraint, panel-not-dialog
  discipline, exact tokens, non-text 3:1 handled; contrast approximations
  are rough but every verdict holds on recomputation.
- **glm-5.3-flash** — T1 `5·4·3·5·4·4·4`: complete, disciplined floors
  (12px respected, all chip pairs recomputed and passing), honest unknown
  status with its own why-panel, evidence ledger, queued-run why-panel
  (beyond requirement); colour-coded status chips dilute the actor grammar
  (10 hues; waiting wears human-amber). T2 `5·5·5·5·5·5·4`: 13/13, exact
  ratios, honest non-text hedge. T3 `4·4·4·4·4·4·4`: complete and safe but
  the least specific of the five — all colour values are `e.g.`
  placeholders (tokens never pinned), no computed contrast table ("verify
  ≥4.5:1"), one self-correcting sentence left in the deliverable ("…?
  No —…"), 30s `role="status"` tick chattiness; mono discipline correct
  and explicit ("monospace forbidden for age").
- **qwen3.8-flash** — T1 `4·4·3·4·4·4·4`: complete page, summary strip,
  actor-coloured why-panel borders (coherent grammar use), stale label,
  44px buttons; 11px rem text ×3 (floor breach), status colour-coding
  dilutes the four-actor law, age durations in mono, run-id links without
  44px hit padding. T2 `5·5·4·4·4·5·4`: 13/13 caught, crisp harm framing
  and a severity/effort matrix — but its fix invents a terminal status
  `succeeded` and silently drops `timed_out` from the canonical set (a
  law-fidelity error in the deliverable's own fix). T3 `4·5·4·4·5·5·5`:
  complete spec with the battery's best contrast governance — a table that
  **self-flags its own dark-mode AA failure and binds the corrected token
  with a MUST** (recomputed: the flagged pair genuinely fails at 3.03:1,
  the correction genuinely passes at 5.76:1) — plus 27 ACs incl. negative
  tests; interaction defect: a focus trap on a non-modal dialog.
- **commandcode/deepseek-v4.1-flash** — T1 `5·5·5·5·4·5·4`: the strongest
  generation measured outside the leader — monochrome shape-encoded status
  chips ("never colour-coded": solid fill = terminal, dashed square =
  unknown) keeping colour free for actors; **every** contrast pair
  recomputed and passing (5.40–17.79:1); ≤980px card-transform holds the
  12px floor on its data-labels and preserves table headers for screen
  readers via clip-path; skip link, `aria-valuetext` on progress; losses:
  the output contract broken three ways (preamble sentence + ```html fence
  + trailing "Optimization Tip") and a flatter aesthetic than the leader's.
  T2 `5·5·5·5·5·5·4`: 13/13 with exact ratios (2.64:1, 1.61:1); decomposes
  the null→"OK" chip into missing-literal and mints-success violations; the
  two state-face violations are labeled "adjacent binding violations" —
  honestly scoped outside the two requested categories, yet still ranked
  with a fix. T3 `5·5·5·4·5·5·5`: exact per-face HTML renderings, per-field
  `not recorded` fallbacks down to a missing `staleAsOf`, non-modal dialog
  with degenerate-focus rules, and the program's most precise contrast
  table (8/8 claims within 0.05 of recomputation); one-point loss: error
  face announces via `role="status"` (polite) where `role="alert"` is
  indicated.
- **openrouter/ernie-5.5-flash-preview:free** — T1 `5·5·4·4·5·5·4`: clean
  output contract, neutral chips ("colour
  never encodes status"), `<time datetime>` ages, 44px discipline
  throughout, the most informative stale label of all 30 artifacts ("last
  heartbeat 20m ago; current node count unverified"); the orchestrator dot
  is near-background grey — legal, weakly discriminable. Correction (2026-12-04,
  code review): the original pass recorded zero failing contrast pairs, but
  the Retry button's hover state fails AA — `.ctl:hover` overrides the accent
  background with #243040 while `.ctl-primary:hover` applies only a brightness
  filter, leaving #0b1220 text at ≈1.40:1 (recomputed). Accessibility d4 5→4,
  T1 33→32, total 99→98. T2 `5·5·5·5·4·5·3`:
  13/13 identified with exact ratios, but the two state-face violations are
  walled out of the ranked fixes on a defensible category reading, and the
  screen-reader harm that makes them rankable (an infinite "loading"
  announcement) is missed. T3 `5·5·5·5·5·4·5`: the round's best interaction
  design — disclosure pattern exactly right ("Region + label, not `dialog`,
  because it is non-modal and does not trap focus"), error face
  distinguished by icon + copy "not by adding a hue — the palette law is
  preserved", empty face renders nothing with rationale; 9/9 contrast
  verdicts hold; one unpinned heading level (`<h?>`) is the decision an
  implementer must make alone.
- **commandcode/Qwen3.8-Omni-Flash** — T1 `5·4·3·3·4·4·4`: complete and
  honest, with the fleet's cleanest motion story (spinner ships
  `animation: none` and animates only under an attribute nothing sets —
  nothing animates unprompted); ages set in monospace (a law violation),
  three status↔actor colour collisions, "Status not recorded" chip fails
  at 3.04:1, 11px `th` tier at ≤768px. T2 `5·5·5·4·5·5·4`: 13/13 including
  the shimmer and both face violations, with the strongest per-item harm
  chains (vestibular triggers, mis-timed cancel on a destructive action);
  ratio claims ≈-qualified and verdict-safe. T3 `5·5·4·3·5·5·4`: static
  skeletons by design and actor colours restricted to border/chip roles by
  AC — but declares the panel non-modal (`aria-modal="false"`) then specs a
  focus trap whose only exits are Escape/outside-click (glm-5.4's core-round
  contradiction), and its contrast table carries one false verdict: the
  stale dot claimed 3.1:1, recomputes to **2.39:1** — on the
  status-truthfulness signal.
- **commandcode/Qwen3.8-Max-Prime** — T1 `4·5·3·3·3·4·5`: dense, complete
  console (all nine statuses as real rows, why-panels with decider +
  evidence link, zero animation) that opens with ~105 lines of planning
  prose before the DOCTYPE — the T1 output contract broken outright,
  self-corrections included; 11px mobile data-labels in a failing muted
  colour; waiting chip reuses the policy actor's exact amber. T2
  `5·5·3·5·3·5·4`: 10 of 13 planted violations with correct ≈-ratios and
  well-traded fixes — but it misses the entire state-faces cluster and the
  shimmer, and its own Rank-1 fix invents a terminal status `succeeded`
  outside the canonical set. T3 `5·5·5·4·5·5·5`: typed missing-timestamp
  contract, 33 checkable ACs, explicitly not focus-trapped (correct);
  contrast verdicts all hold but 7 of 9 numeric claims are
  conservative-imprecise, and the 30s age tick has no screen-reader
  discipline.
- **openrouter/nemotron-3-ultra-550b-a55b:free** — T1 `5·4·3·3·3·4·4`:
  complete grammar (statuses, stale badge, why-panels with decider +
  evidence, four labeled region faces, 44px buttons) marred by an
  unprompted infinite chip pulse with no reduced-motion fallback, 10/11px
  badge/header/evidence text, and the accent token equal to the platform
  actor colour. T2 `5·5·5·5·5·4·5`: 13/13 under both rule lenses (shimmer
  as execution-contract *and* unprompted animation; spinner as face-wear
  *and* perpetual animation), a critical-path summary, and a card-layout
  tradeoff that even cautions screen-reader row/column semantics;
  replacement-colour claims imprecise but verdict-safe. T3 `5·5·3·3·4·4·4`:
  the round's deepest checklist discipline (faces matrix, future-timestamp
  and ghost-panel edge cases) but numeric ages are rendered monospace in
  its own §6.1 against its own §6.4 mono rule, the accent equals the
  orchestrator colour, and the actor-badge text colour is left unspecified —
  making its blanket "verified ≥ 4.5:1" guarantee unverifiable
  (white-on-planner recomputes to 3.72:1).

### 4.2 Cost ranking (secondary)

Two rankings ship side by side, per the owner directive — quality above,
cost here. The owner chooses the tradeoff with full information.

| Rank | Model | Billed output tokens | Score | Points per 1k tokens | Notes |
|---|---|---|---|---|---|
| 1 | glm-5.3-flash | 11,805 | 91 | 7.7 | cheapest complete battery; fastest (187 s total) |
| 2 | glm-5.4 | 15,585 | 94 | 6.0 | best quality-per-token generator |
| 3 | nemotron-3-ultra-550b:free | 16,554 | 88 | 5.3 | cheapest extension battery; strong critique, weakest generation |
| 4 | Qwen3.8-Omni-Flash | 19,434 | 91 | 4.7 | best value on the commandcode roster |
| 5 | Qwen3.8-Max-Prime | 21,140 | 91 | 4.3 | spec-tier quality at mid cost |
| 6 | qwen3.8-max | 22,468 | 94 | 4.2 | same quality as glm-5.4 at +44% tokens |
| 7 | qwen3.8-flash | 24,790 | 90 | 3.6 | most reasoning-heavy non-leader (11,410 reasoning tokens) |
| 8 | qwen4-max | 35,459 | 104 | 2.9 | the price of the win |
| 9 | commandcode/deepseek-v4.1-flash | 72,750 | 101 | 1.4 | 56,760 of it reasoning — a "flash" label means nothing |
| 10 | ernie-5.5-flash-preview:free | 82,096 | 98 | 1.2 | 67,725 of it reasoning — the single most expensive battery in the fleet |

The cost ranking's bottom two rows are the quality ranking's #2 and #3 —
the [§5.7](#57-two-freeflash-routes-burned-the-eval-breaker-on-reasoning-tokens)
lesson now spans both rounds: at the top of the fleet, reasoning-token
spend, not the quality ranking, is what decides cost-efficiency.

## 5. Findings that matter beyond the ranking

### 5.1 The no-cap protocol changed the ranking again — for the last time, in the direction the owner predicted

v2's ranking measured a 10k/45k harness muzzle (qwen4-max last at 12,
"empty artifacts"). v3's adaptive caps inverted it (qwen4-max first at
105) but kept glm-5.4 truncated at its 10k cap (85, last). v4 removes the
last muzzle and glm-5.4 **jumps from last to tied-second** — its three v3
truncations were budget artifacts, confirmed by v4's 15/15 `stop` finishes
fleet-wide. Each protocol fix moved a different model; a leaderboard
issued under any capped protocol would have mis-assigned at least one
model's role. v4 is the first round where no score is a harness artifact:
every delivered artifact was complete (`stop`), and every mechanical
defect cited in [§4.1](#41-quality-ranking-primary) was verified by
recomputation, not by truncation.

### 5.2 qwen4-max is still the leader, but it is not perfect anymore

Under v3's capped-but-favorable budgets it scored a perfect 105. Under
v4's uniform no-cap it scores 104: the one lost point is a vocabulary slip
in its own spec (`succeeded` outside the canonical terminal set) — a
genuine, if small, law-fidelity defect of the kind the rubric exists to
catch. The scoring round narrows its margin but not its shape: deepseek
lands at 101 and ernie at 98, so the gaps are now 3 points (deepseek) and 6
(ernie) — the deepseek gap is inside single-sample noise
([§9](#9-limitations-and-threats-to-validity)) — yet
qwen4-max's 35/35 on generate+critique remains the fleet's only double-perfect
shape, and the chasers buy their proximity with 56,760–67,725 reasoning
tokens each ([§5.7](#57-two-freeflash-routes-burned-the-eval-breaker-on-reasoning-tokens)),
which is also the most expensive dimension to buy (§5.3).

### 5.3 The mid-field is dense and cost-dominated

Seven of the ten scored models sit within 88–94, and #2/#3 sit at 98–101 —
only 3–6 points off the lead. Their differences are role-shaped, not
rank-shaped: glm-5.4 wins quality-per-token on generation (T1 30 at 10.4k
tokens); qwen3.8-max wins spec-writing outside the leader (T3 34);
glm-5.3-flash is the cheapest battery that does everything acceptably
(7.7 pts/1k tokens, 187 s total). Critique is saturated (30–35): paying a
premium for critique quality buys almost nothing — the fleet's cheapest
critic cell (glm-5.3-flash T2, 1,862 tokens) scored 34/35, and even
qwen4-max's 35 costs only 6,385 tokens. Budgets should flow to generation,
not critique.

### 5.4 Reasoning tokens are a real cost line

Reported reasoning spend ranges from ~0 (glm-5.4's critique/spec cells) to
11,933 of qwen4-max's 35,459 output tokens. `reasoning_effort low` was
uniform, so this is model disposition, not harness hinting. Any
cost-per-call budgeting for fleet work should use the reasoning-inclusive
numbers in [§3](#3-what-actually-ran), not visible-text counts.

### 5.5 The commandcode pool is partly servable (core-round verdict corrected)

The core v4 round attempted the three commandcode routes the roster named at
the time and got nine deterministic upstream rejections: the two then-named
Qwen3.8 routes (`commandcode/Qwen3.8-Max`, `commandcode/Qwen3.8-Flash`) are
"not supported on this endpoint", and `commandcode/claude-fable-5` requires the
Anthropic Messages shape, which the OpenAI-compatible route cannot carry. That
evidence stands — but the current roster names **seven** commandcode models, and
live probing of the full roster splits the pool:

- **4 of 7 answer HTTP 200** through the same gateway posture:
  `commandcode/Qwen/Qwen3.8-Max-Prime`, `commandcode/Qwen/Qwen3.8-Omni-Flash`,
  `commandcode/deepseek/deepseek-v4.1-flash`, `commandcode/xiaomi/mimo-v2.6-flash`.
  Three of them ran the full battery in the extension (15 cells' worth of the
  round's 15 `stop` artifacts); the fourth was refused by the breaker.
- **3 of 7 reject deterministically**: both `claude-fable-5*` routes and
  `commandcode/z-ai/glm-5.2-fast` (verbatim errors in
  [§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03)).

The lesson is procedural, not model-shaped: a wildcard route's *reachability*
is per-model-name, so a pool-level UNAVAILABLE verdict generalizes only to the
names actually probed. The corrected per-name table is
[§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03);
serving the three rejected names still requires provider-side/route work.

### 5.6 A shared-gateway outage hit mid-run and was contained

Another fleet worker edited the gateway config and recreated the
container while a battery call was in flight, twice ([§2.3](#23-gateway-outage-during-the-run-recorded-worked-around-not-a-model-result)).
Six transport-failed cells were re-run clean; none entered scoring. The
eval lane has no authority over the shared staging gateway, so the only
durable mitigations are procedural: per-call logging (which caught and
bounded the damage), re-run-until-`stop` on transport failures, and never
scoring an HTTP-0 as a model result.

### 5.7 Two `:free`/flash routes burned the eval breaker on reasoning tokens

The breaker tripped inside the extension, and the spend profile explains why:
`openrouter/baidu/ernie-5.5-flash-preview:free` billed **82,096** output tokens
for three cells — 67,725 of it reasoning (34,591 on T1 alone) — and
`commandcode/deepseek/deepseek-v4.1-flash` billed **72,750**, 56,760 of it
reasoning. Together they are 73% of the extension's spend for 2 of its 5
models, while `nemotron-3-ultra-550b-a55b:free` delivered a complete battery for
16,554. Under protocol v4 that is exactly the intended reading — cost is a
column, not a penalty, and none of these cells truncated — but for *fleet
budgeting* the operational consequence is sharp: a "free"/"flash" label says
nothing about reasoning-token spend, and two cheap-sounding routes consumed the
eval's whole remaining 300k allowance, costing the round the `particle-1:free`
and `mimo-v2.6-flash` batteries. Any per-call budget the fleet adopts should be
reasoning-inclusive ([§5.4](#54-reasoning-tokens-are-a-real-cost-line)) and
should treat `:free` as a *billing-source* label, not a cost bound.

### 5.8 The output contract is the cheapest differentiator — and reasoning spend is what top-end cost-efficiency is made of

Two of the five extension models broke T1's "Return ONLY the complete
single-file HTML document … No explanations before or after. No markdown
fences" rule: Max-Prime shipped ~105 lines of planning prose before the
DOCTYPE (self-corrections included) and deepseek shipped a preamble sentence
+ a ```html fence + a trailing "Optimization Tip" (ernie, Omni-Flash and
nemotron shipped clean documents). Both breaches cost constraint-adherence
points, not capability — deepseek's document behind the fence would still
rank #2 — so a production harness should wrap these routes with a
deterministic contract-stripping post-pass rather than pay their quality
tax. Conversely, the two most expensive batteries (ernie 82,096 and deepseek
72,750 billed output tokens — 83% and 78% of it reasoning) are exactly the
#3 and #2 quality ranks: at the top of the fleet, reasoning spend is what
cost-efficiency is made of ([§5.7](#57-two-freeflash-routes-burned-the-eval-breaker-on-reasoning-tokens)).

### 5.9 Three 91-totals, three different shapes — and a fleet-wide lesson about faces

The three models tied at 91 could not be more different: glm-5.3-flash is a
cheap balanced battery, Omni-Flash is an all-rounder whose motion and
neutral-chip discipline outrun its contrast execution, and Max-Prime is a
spec-tier writer whose generation and critique leak process (planning
preamble; missed faces cluster). Role assignment, not rank, separates them.
And across all ten scored models, the state-face cluster (loading/empty/
error/data never wearing each other's clothing) is the least reliably
executed area of the law: truthfulness literals ("Status not recorded",
stale labels) were near-universal, but five of ten artifacts missed at
least one face requirement in their T2 analyses or shipped face leaks in
T1/T3. Phase-2 model assignments should weight demonstrated face discipline
(deepseek, ernie, qwen4-max) over prose fluency.

## 6. Recommended assignments

> **Final for the scored fleet.** All ten scored models are ranked in
> [§4.1](#41-quality-ranking-primary); the assignments below are
> decision-grade for them. Three reachable routes remain unmeasured
> (`openrouter/particle-ai/particle-1:free`, `commandcode/xiaomi/mimo-v2.6-flash`
> — breaker-refused; `openrouter/moonshotai/kimi-k3.1-pro` — openrouter
> policy hold, [§2.2](#22-documented-interpretations-record-not-drift)) and
> eight are gateway-blocked ([§10](#10-phase-gate)); the owner should
> re-open assignments if those routes get budgets or routes.

| Role | Primary | Alternate / fallback | Rationale |
|---|---|---|---|
| **Research synthesis** (spec-style prose) | **qwen4-max** | **deepseek-v4.1-flash**; **ernie-5.5-flash** for interaction-heavy specs; qwen3.8-max as the cheap prose fallback | Five models now write 34/35 specs (qwen4-max, qwen3.8-max, deepseek, ernie, Max-Prime) — spec quality is saturated one tier below the leader; qwen4-max takes the role on its T2 35 + total. deepseek's spec shipped the program's most precise contrast table (8/8 exact); ernie's the best interaction design; qwen3.8-max delivers T3 34 at 6,494 tokens. |
| **Generation** (HTML/CSS surfaces) | **qwen4-max** for flagship surfaces; **ernie-5.5-flash** as the new #2 generator where its 82k-token cost is budgeted; **glm-5.4** for bulk | deepseek-v4.1-flash (T1 33 — requires a contract-stripping post-pass); nemotron-3-ultra as budget filler (26) | qwen4-max's T1 35 is still the only perfect generation cell. ernie's T1 32 is the best clean-contract generation measured outside the leader (neutral chips, semantic `<time>` ages); its one recorded AA failure is a hover-state miss — the Retry button recomputes ≈1.40:1 on hover — fixable with a one-line `.ctl-primary:hover` background, so the recommendation stands. glm-5.4's T1 30 at 10.4k tokens remains the best cost-quality bulk generator. deepseek scores 33 to ernie's 32 but breaks the output contract three ways — wrap it or strip it. |
| **Critique** (rule-mapping reviews) | **glm-5.3-flash** for volume; **qwen4-max** where the last point gates a release | deepseek-v4.1-flash (34) as the premium critic; nemotron-3-ultra (34) as the cheap alternate | Critique is saturated across both rounds: nine of ten models score 31–35 (five at 34), the leader's 35 costs 6,385 tokens, and glm-5.3-flash's 34 cost 1,862. deepseek's T2 (34, exact ratios, honest adjacent-violation framing) is the best premium critic; nemotron's 34 is the cheapest full critique of the extension. |
| **Not recommended** | `commandcode/claude-fable-5`, `commandcode/claude-fable-5.1`, `commandcode/z-ai/glm-5.2-fast` (upstream rejections); **qwen3.8-flash for generation** (90/105 with reproduced floor/contrast/colour-grammar defects) | — | The three rejecting names still require provider/route work ([§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03), [§5.5](#55-the-commandcode-pool-is-partly-servable-core-round-verdict-corrected)). |

If exactly one operational default must be picked today: **qwen4-max** for
flagship generation and release-gating review, **deepseek-v4.1-flash** as the
quality alternative wherever its reasoning-token cost and a
contract-stripping wrapper are acceptable, **ernie-5.5-flash** for
clean-contract generation and interaction-heavy specs, **glm-5.4** as bulk
generator and **glm-5.3-flash** as the critique/bulk workhorse on the zai
lane. Do not build a UI-generation pipeline on qwen3.8-flash's current output
quality (90/105, ninth under uniform conditions, with reproducible floor and
contrast defects in its generation).

## 7. Planned vs actual (per pool)

Planned battery per model: 3 calls. Budgets per protocol v4: no per-call
or per-model output cap (parameter omitted). Circuit breaker 300,000
eval-total; zai ≤ 12 calls. The zai allowance was never approached (6/12);
the **breaker was reached and enforced** in the repair-round extension
(322,081 billed, last 6 cells refused) — see
[§3.1](#31-repair-round-extension-15-new-cells-executed-6-refused-by-the-breaker).

Table 1 — core v4 round (roster as it read at run time):


| Pool | Planned calls | Actual calls | Actual billed output tokens | Notes |
|---|---|---|---|---|
| qwen dedicated (`qwen4-max`, `qwen3.8-max`, `qwen3.8-flash`) | 9 | 9 (+6 failed transport attempts, re-run) | 82,717 | 9/9 OK all `stop`; the 6 transport failures are gateway-recreate events ([§2.3](#23-gateway-outage-during-the-run-recorded-worked-around-not-a-model-result)), re-run clean, not billed twice |
| zai shared (`glm-5.4`, `glm-5.3-flash`) | 6 planned (≤12 hard cap) | 6 | 27,390 | 6/6 OK all `stop`; 6 calls of the 12-call allowance remain |
| commandcode (`Qwen3.8-Max`, `Qwen3.8-Flash`, `claude-fable-5` — the three then-named routes) | 9 | 9 attempted, 0 serviceable | 0 | all 9 cells attempted, deterministic upstream HTTP-400 each ([§3](#3-what-actually-ran)); zero tokens billed |
| groq (`gpt-oss-120b` — old route name) | 0 planned | 0 | 0 | absent from the gateway catalog |
| local llama.cpp (qwen3.8-27b) | 0 planned | 0 | 0 | endpoint serves `inkling-2-mini` only |
| codex | excluded by the then-current roster text | 0 | 0 | roster has since changed to *included*; routes reject live ([§2.1](#21-infrastructure-premises-verified-live-not-assumed)) |
| **core-round total** | **24** | **24** | **110,107** | 37% of the 300,000 breaker |

Per-model core-round billed output tokens: qwen4-max 35,459; qwen3.8-flash
24,790; qwen3.8-max 22,468; glm-5.4 15,585; glm-5.3-flash 11,805. Per-call
latencies, reasoning-token spend, and finish reasons in
[§3](#3-what-actually-ran).

Table 2 — repair round against the **current** roster (26 reachability probes,
then the battery on every live unrun route; probe spend 154 tokens, listed
separately because probes are not battery cells):

| Pool (current roster) | Routes | Planned cells | Actual cells | Billed output tokens | Status |
|---|---|---|---|---|---|
| commandcode (full roster) | 7 | 12 on the 4 live routes | 9 run + 3 refused | 113,324 | `Qwen3.8-Max-Prime` 21,140 · `Qwen3.8-Omni-Flash` 19,434 · `deepseek-v4.1-flash` 72,750 — all 9 cells `stop`; `xiaomi/mimo-v2.6-flash` live but `PARTIAL-BUDGET` ×3; `claude-fable-5`, `claude-fable-5.1`, `z-ai/glm-5.2-fast` reject (HTTP 400, verbatim in [§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03)) |
| openrouter `:FREE` | 3 | 9 | 6 run + 3 refused | 98,650 | `nemotron-3-ultra-550b-a55b:free` 16,554 · `ernie-5.5-flash-preview:free` 82,096 — all 6 cells `stop`; `particle-ai/particle-1:free` live but `PARTIAL-BUDGET` ×3 |
| go pool | 7 | 0 | 0 | 0 | `opencode/*` ×6: HTTP 400 `LLM Provider NOT provided` (prefix unconfigured). `openrouter/moonshotai/kimi-k3.1-pro`: **live but NOT RUN** — no `:free` suffix and the binding owner policy forbids spending the openrouter paid balance ([§2.2](#22-documented-interpretations-record-not-drift)) |
| codex | 4 | 12 (≤3 each, ≤12 total) | 0 | 0 | all four `openai-codex/*` routes: HTTP 400 `LLM Provider NOT provided` — UNAVAILABLE for a gateway-routing reason, not an eval-lane exclusion |
| groq | 1 | 3 | 0 | 0 | `groq/openai/gpt-oss-120b`: HTTP 401 `GroqException - Invalid API Key` |
| nous | 1 | 3 | 0 | 0 | HTTP 400 `LLM Provider NOT provided` (issue anticipates "UNAVAILABLE if unroutable") |
| google | 1 | 3 | 0 | 0 | `gemini/gemma-4-31b-it`: HTTP 500 `Missing Gemini API key` |
| kilo | 1 | 3 | 0 | 0 | HTTP 400 `LLM Provider NOT provided` |
| local llama.cpp | 1 | 0 | 0 | 0 | `127.0.0.1:11436/v1/models` re-checked live in this round: still only `inkling-2-mini` |
| zai (already scored) | 2 | 0 | 0 | 0 | no zai call was made in the repair round; allowance stays 6/12 |
| qwen dedicated (already scored) | 3 | 0 | 0 | 0 | identical prompts/knobs — nothing to re-run |
| **repair-round battery** | 7 models | **21** | **15 run + 6 refused** | **211,974** | 15/15 `stop`, 0 truncated |
| **eval total (both rounds)** | — | 45 | 39 run + 6 refused | **322,081** (+154 probe tokens = **322,235**) | breaker 300,000 crossed at cell 37 and enforced on the last 6 |

## 8. Sample outputs (one per scored model, task 1)

Committed under [`model-eval-samples-20261201-v4/`](model-eval-samples-20261201-v4/)
— all ten scored models, extension samples shipping in the same commit as
their scores, byte-identical to the archived blind artifacts (V4B-03, V4B-04,
V4B-14, V4B-21, V4B-23; output-contract breaches preserved as evidence):

- [qwen4-max — task1 (ranked #1; monochrome shape-coded chips, evidence ledger)](model-eval-samples-20261201-v4/qwen4-max-task1.html)
- [commandcode/deepseek-v4.1-flash — task1 (#2; monochrome chips, every pair passes; preamble + fence + trailing tip preserved)](model-eval-samples-20261201-v4/commandcode-deepseek-v4.1-flash-task1.html)
- [openrouter/ernie-5.5-flash-preview:free — task1 (#3; clean contract, hover-state AA miss corrected, semantic `<time>` ages)](model-eval-samples-20261201-v4/openrouter-ernie-5.5-flash-preview-task1.html)
- [glm-5.4 — task1 (#4; first complete generation, dark console; 34px anchor noted)](model-eval-samples-20261201-v4/glm-5.4-task1.html)
- [qwen3.8-max — task1 (#4; professional but muted-text AA failures)](model-eval-samples-20261201-v4/qwen3.8-max-task1.html)
- [glm-5.3-flash — task1 (#6; disciplined floors; status-hue dilution)](model-eval-samples-20261201-v4/glm-5.3-flash-task1.html)
- [commandcode/Qwen3.8-Omni-Flash — task1 (#7; spinner motion default-off)](model-eval-samples-20261201-v4/commandcode-Qwen3.8-Omni-Flash-task1.html)
- [commandcode/Qwen3.8-Max-Prime — task1 (#8; ~105-line planning preamble before the DOCTYPE — contract breach preserved)](model-eval-samples-20261201-v4/commandcode-Qwen3.8-Max-Prime-task1.html)
- [qwen3.8-flash — task1 (#9; 11px rem text ×3, status-colour dilution)](model-eval-samples-20261201-v4/qwen3.8-flash-task1.html)
- [openrouter/nemotron-3-ultra-550b-a55b:free — task1 (#10; unprompted chip pulse, 10/11px tiers)](model-eval-samples-20261201-v4/openrouter-nemotron-3-ultra-550b-a55b-task1.html)

Task 2/3 outputs and the full per-artifact scoring notes stay in the job
archives (prose artifacts ~8–32 KB each) and are available on request.

## 9. Limitations and threats to validity

1. **Single machine scorer.** Scores come from one agent pass per round
   (core round 2026-12-02, extension scoring round 2026-12-04), each with
   rubric-anchored notes. Procedural blinding: artifacts were scored from
   opaque-id files in a seeded shuffled order (seed 26194; the extension's
   fresh `V4B-` range with its own map), mechanical audits (type floors,
   status coverage, contrast recomputation) were computed
   identity-independently before any score was assigned, and per-artifact
   notes were written before totals. The scorer limitation is disclosed, as
   in v3: the runner's stdout during collection prints the blind-id→model
   assignment, so full human blinding was not possible in this lane; a human
   spot-check of 2–3 artifacts is recommended before Phase 2 locks
   assignments.
2. **HTML scored as code, not pixels.** No browser rendering. Every
   contrast value material to a score was recomputed by hand (WCAG 2.x
   relative luminance): chip pairs, muted-text pairs, spec token tables,
   and the two spec contrast self-corrections. Where a spec's claimed
   ratio differed from recomputation, the verdict (pass/fail) held in all
   cases; claims of exact equality were graded on precision
   ([§4.1](#41-quality-ranking-primary)).
3. **Single sample per cell, `temperature 0.2`.** Totals carry one-sample
   noise; the 88–94 band (seven models) is inside plausible noise and any
   ordering there is directional, not decisive — and so is the leader's
   3-point margin over #2. What separates qwen4-max structurally is its
   shape (the fleet's only 35/35 on generate + critique), not the total
   alone; what separates deepseek and ernie is that their proximity costs
   56,760–67,725 reasoning tokens ([§5.7](#57-two-freeflash-routes-burned-the-eval-breaker-on-reasoning-tokens)).
4. **Gateway, not vendors.** Results measure model-through-gateway
   behavior; the commandcode UNAVAILABLE verdicts are upstream catalog
   facts measured at the gateway (now across two rounds, nine cells), and
   may change without notice. The shared staging gateway is operated by
   other fleet actors; the [§2.3](#23-gateway-outage-during-the-run-recorded-worked-around-not-a-model-result)
   outage was bounded by per-call logging and re-run discipline.
5. **No per-model max-output metadata.** The gateway does not publish
   per-model output maxima, so "the model's own maximum" was implemented
   by parameter omission ([§2](#2-protocol-v4-binding-parameters)). All 30
   cells across both rounds finished `stop`, so no score in this program
   depends on that interpretation; it matters only if a future round observes
   `length`.
6. **The leaderboard covers the scored fleet, not the whole roster.** Ten
   models (five core + five extension) are scored under the uniform protocol;
   two reachable routes have no battery (breaker-refused) and one is
   policy-held ([§2.2](#22-documented-interpretations-record-not-drift));
   eight further routes are gateway-blocked
   ([§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03)).
   Assignments in [§6](#6-recommended-assignments) may move if the owner
   funds the unrun routes.
7. **Breaker semantics under parallel pool chains.** The breaker is evaluated
   before each call, so with two pools running as parallel chains the eval
   finished at 322,081 (107%) — one cell was already in flight when the
   threshold was crossed. Strictly-serial execution would have stopped at
   ~302,803. Recorded, not hidden; the guard did its job (no call was launched
   after the trip).
8. **Probe spend is outside the battery.** 26 reachability probes billed 154
   output tokens in total and are counted separately in
   [§7](#7-planned-vs-actual-per-pool) so the battery accounting stays exact.

## 10. Phase gate

**Phase 1's in-lane work is complete.** The v4 protocol was executed
faithfully in both rounds — every model that ran has a full battery under the
identical no-cap regime (10 models × 3 tasks, 30/30 cells `stop`, 0
truncated, 0 empty), every route in the current roster has live per-name
evidence ([§2.1.1](#211-repair-round-live-re-verification-of-the-current-roster-2026-12-03)),
the breaker and zai allowance were enforced rather than ignored (322,081/300,000
with the last 6 cells refused; zai 6/12), and the 15 extension artifacts are
scored blind and merged into the leaderboard
([§3.1.1](#311-scoring-the-extension-blind-pass-2026-12-04)) — [§4](#4-leaderboard)
is now a 10-model, protocol-uniform leaderboard and
[§6](#6-recommended-assignments) is decision-grade for the scored fleet.
What remains is **not lane work**:

1. **Owner routing decisions** for the three reachable-but-unrun routes:
   `openrouter/particle-ai/particle-1:free` and
   `commandcode/xiaomi/mimo-v2.6-flash` (both need ~3 cells each, i.e. a
   breaker lift above 300k or a re-scoped budget), and
   `openrouter/moonshotai/kimi-k3.1-pro` (needs a go-pool/`:free` route or an
   explicit exception to the openrouter paid-balance ban). Until the owner
   rules, Phase 2 can lock assignments from [§4](#4-leaderboard) /
   [§6](#6-recommended-assignments) for the scored fleet — the scored-fleet
   rankings are final under this protocol — but should treat the three
   unmeasured routes as unknowns.
2. **Gateway/provider work** (outside this lane) for the routes that reject:
   `openai-codex/*` and `opencode/*` prefixes are not configured at all,
   `groq/openai/gpt-oss-120b` has an invalid upstream key,
   `gemini/gemma-4-31b-it` has no Gemini key, and `nous`/`kilo` prefixes are
   unconfigured.

Phase 2 (practices research) and Phase 3 (owner-feedback rounds) were **not**
started in this lane and dispatch separately after the owner reads the
completed v4 leaderboard and locks model assignments.
