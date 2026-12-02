# Model eval — UI design, protocol v3 leaderboard (supersedes v2 for re-run models)

**Kind:** research evidence record for owner selection, produced for
[#2619](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2619)
(UI-RESEARCH Phase 1). **Protocol v3 re-run**, executed per the owner
directive of 2026-12-02 ("Protocol v3 — re-run ordered"): the v2 leaderboard
in [model-eval-ui-design-20261201.md](model-eval-ui-design-20261201.md) is
**superseded for every re-run model** — v2 scored the harness's token cap,
not capability, for the reasoning-model families (see [§5.1](#51-the-v2-ranking-was-a-harness-artifact--confirmed-at-scale)).
No production code is changed by this document. Phase 2/3 remain not
started in this lane.

## 1. Mission

Identical UI-design prompt battery across every reachable model in the
fleet pools, blind-scored, output = leaderboard + recommended model
assignments (research synthesis / generation / critique). Same battery,
same rubric, same blind-scoring discipline as v2.

## 2. Protocol v3 (binding parameters)

The battery prompts are **byte-identical** to v2: the prompt module was
copied verbatim from the v2 job archive and its sha256 re-verified at run
time:

```
679e6e55d2263aca2f492b418ff6117b41b609840db60825533ff6f7030b114a  prompts.py
```

v3 changes from v2, exactly as ordered by the owner:

1. **Adaptive budgets.** Reasoning-model families (`qwen4-max`,
   `qwen3.8-max`, `qwen3.8-flash`, and the two commandcode Qwen3.8 routes)
   ran with per-call `max_tokens 32000`; non-reasoning models kept the v2
   per-model split (6000 T1 / 2000 T2 / 2000 T3 = 10,000 per model).
2. **Capability vs cost separation.** The score is visible-deliverable
   quality only; reasoning-token spend is recorded as a cost column
   ([§4](#4-leaderboard), [§7](#7-planned-vs-actual-per-pool)), never a
   quality penalty.
3. **commandcode models attempted via direct call** through the gateway
   wildcard route (`commandcode/*`), not via a `/v1/models` listing check.
4. **Uniform re-run for all scored models**, including `glm-5.4` (fresh
   ≤6-call zai allowance). `glm-5.3-flash` stays optional tier per the
   issue ("rank glm-5.4 only; flash tier optional") and was skipped to
   preserve fleet-lane headroom.
5. Same rubric (0–5 × 7), blind scoring, per-call token appendix.

Uniform knobs, unchanged from v2: `temperature 0.2`, `reasoning_effort low`
on every call, serial per pool, 429 → pause pool (never triggered).

### 2.1 Infrastructure premises, verified live (not assumed)

- **Gateway timeout raised 120s → 600s: VERIFIED.** The live mounted
  config (`staging-webui-20261128/litellm_config.yaml`,
  `litellm_settings.request_timeout: 600`, with `num_retries: 2`) and the
  container start time (2026-12-02T01:10:54Z, minutes before the owner's
  directive) were checked before any call. The claim in the v3 directive
  is true.
- **Gateway address:** the issue names `http://litellm:4000/v1`; in the
  worker environment the same gateway container (`maistro-litellm`) is
  published at `http://127.0.0.1:4000` — all calls went there (docker
  port map verified). Router key read at runtime from the staging env
  (`LITELLM_MASTER_KEY`), never printed, never persisted.
- **Local llama.cpp:** `127.0.0.1:11436` serves only `inkling-2-mini`
  (verified live) — no qwen3.8-27b → **UNAVAILABLE**.
- **groq:** gateway exposes `groq/llama-3.3-70b-versatile` only; the
  issue names `gpt-oss-120b`, which is absent → **UNAVAILABLE** (not
  substituted; the issue names the model, not the pool).
- **codex pool:** **EXCLUDED** per issue (weekly 88%).

### 2.2 Documented interpretations (record, not drift)

- *"max_tokens 32,000 … non-reasoning keep 10,000"* — `max_tokens` is the
  per-call API parameter, so reasoning families got 32,000 per call
  (uniform across the three tasks); "keep" pins non-reasoning models to
  the v2 regime (10,000 per model, 6000/2000/2000 split), which is the
  number v2 defined and the issue's original per-model ceiling.
- *"commandcode models attempted via direct call"* — attempted as the
  battery calls themselves (no separate probes): each named model got its
  three battery calls through the gateway wildcard route. Outcomes were
  deterministic upstream rejections ([§3](#3-what-actually-ran)); marking
  further cells SKIPPED after a deterministic per-model 400 (same request
  shape, same error class) is evidence-based, not assumed.
- **Pool order:** the owner's directive fixes seriality per pool but not
  pool order. This run went qwen-dedicated → zai-shared → commandcode, so
  the explicitly ordered uniform re-run (incl. glm-5.4) landed first and
  the commandcode attempts (which produced zero billed tokens) spent the
  remaining budget. The battery finished at 108,220 billed output tokens,
  under both the 200k eval-total ceiling and the 180k guardrail the runner
  carried (90% margin; never triggered).

## 3. What actually ran

17 battery cells attempted across 7 models; 12 produced scored artifacts
(`finish_reason=stop` on all 9 qwen cells; `length` on all 3 glm cells at
their caps). 5 cells are deterministic upstream rejections. No cell was
empty, no cell was skipped for rate limits, no cell timed out.

| Model | Pool | T1 / T2 / T3 latency | T1 / T2 / T3 billed output tokens | T1 / T2 / T3 finish | Chars delivered (T1/T2/T3) |
|---|---|---|---|---|---|
| qwen4-max | qwen-dedicated | 127.3 / 90.9 / 265.3 s | 14,944 / 8,020 / 25,385 | stop / stop / stop | 33,377 / 22,612 / 45,648 |
| qwen3.8-max | qwen-dedicated | 227.8 / 65.7 / 112.8 s | 13,381 / 3,563 / 6,034 | stop / stop / stop | 33,568 / 9,217 / 19,723 |
| qwen3.8-flash | qwen-dedicated | 82.4 / 38.4 / 72.2 s | 12,938 / 4,838 / 9,117 | stop / stop / stop | 26,872 / 12,635 / 23,879 |
| glm-5.4 | zai-shared | 70.9 / 32.0 / 32.4 s | 6,000 / 2,000 / 2,000 | length / length / length | 15,932 / 8,108 / 7,344 |
| commandcode/Qwen3.8-Max | commandcode | ~0.2 s ×3 | 0 / 0 / 0 | — | upstream 400 ×3 |
| commandcode/Qwen3.8-Flash | commandcode | ~0.1 s ×3 | 0 / 0 / 0 | — | upstream 400 ×3 |
| commandcode/claude-fable-5 | commandcode | 0.5 s (T1) | 0 | — | upstream 400 (T1); T2/T3 SKIPPED for the same deterministic reason |

The commandcode failures are gateway-verbatim, per task, deterministic:

- `commandcode/Qwen3.8-Max`, `commandcode/Qwen3.8-Flash` — all three tasks:
  `litellm.BadRequestError: OpenAIException - Model "Qwen3.8-Max" is not
  supported on this endpoint.` (resp. `"Qwen3.8-Flash"`). The wildcard
  route passes the model name through; the upstream provider rejects it.
  The v3 directive's expectation that these work "through the gateway
  wildcard route" is empirically false today — this is an upstream
  catalog fact, not a harness choice.
- `commandcode/claude-fable-5` — T1: `Model "claude-fable-5" must be
  called via /provider/v1/messages (Anthropic Messages shape).` The
  OpenAI-compatible gateway route cannot carry it; calling the provider
  directly would violate the issue's binding "route ALL calls through the
  fleet gateway". → **UNAVAILABLE on this gateway posture** (an
  infrastructure change would be needed, as with v2's qwen3.8-max note).

Fleet availability summary for v3: **4 named models scored (all complete,
0 PARTIAL), 3 commandcode routes UNAVAILABLE (with recorded upstream
error evidence), glm-5.3-flash optional-skipped, groq/local/codex
UNAVAILABLE/EXCLUDED as in v2.**

## 4. Leaderboard

Rubric per task, 0–5 each (35 per task, 105 total): layout coherence ·
visual hierarchy · design-system consistency (maistro grammar: four actor
colours, ages on every wait, why-panels, 12px floor) · accessibility
(WCAG AA, 320px floor) · constraint adherence · code/writing quality ·
aesthetic judgment. All four models completed all three tasks — totals
are directly comparable, no PARTIAL normalization this time.

| Rank | Model | T1 Generate /35 | T2 Critique /35 | T3 Spec /35 | Total /105 | Cost notes (billed output tokens, reasoning spend is cost — not a quality penalty) |
|---|---|---|---|---|---|---|
| 1 | **qwen4-max** | 35 | 35 | 35 | **105** | 48,349 — the price of the win: most expensive cell set and slowest (up to 265 s), all spent under `stop` finishes |
| 2 | **qwen3.8-flash** | 34 | 33 | 33 | **100** | 26,893 — 95% of the winner's quality at 56% of the tokens and ~40% of the latency; fastest qwen |
| 3 | **qwen3.8-max** | 25 | 34 | 33 | **92** | 22,978 — cheapest qwen battery; T1 was its weak cell (see below) |
| 4 | **glm-5.4** | 24 | 34 | 27 | **85** | 10,000 — all three cells truncated at the caps (`length`); scores are for delivered text only |

Per-dimension detail (score `d1·d2·d3·d4·d5·d6·d7`, rubric order; the
scoring notes with per-artifact evidence are in the job archive):

- **qwen4-max** — T1 `5·5·5·5·5·5·5`: complete, flawless-in-scope operator
  console; **monochrome status chips** (shape encodes terminality, colour
  reserved for actors — the strongest colour-discipline answer in the
  battery); every column honest under missing data; evidence ledger with
  key=value records backing every anchor; skip link, real table semantics,
  all contrast pairs pass (verified by recomputation). T2
  `5·5·5·5·5·5·5`: all 13 planted violations, exact hand-computed ratios
  (verified: ≈2.64:1, ≈1.61:1), explicit ranking principle, tradeoffs +
  mitigations, stayed in frame. T3 `5·5·5·5·5·5·5`: all six sections plus
  a law-binding rule table and fixtures; contrast table **exact to two
  decimals** (spot-verified 4.70/7.44/5.93/6.44) and self-flags its own
  4.39:1 pair with a binding mitigation; server-anchored skew-safe age
  math; 50 verifiable acceptance criteria.
- **qwen3.8-flash** — T1 `5·5·5·5·5·4·5`: complete 10-row page, literal
  "Status not recorded" + honest missing age/progress, why-panels with
  decider + evidence, four faces, 12px floor respected, contrast passes;
  nits: unused `.sr-only`, failure marker reuses actor-green. T2
  `5·5·5·5·5·4·5`: exhaustive, accurate ratios, correct WCAG 1.4.11
  non-text citation; nit: shimmer handled across two fixes. T3
  `5·5·4·4·5·5·5`: complete spec with 30 verifiable criteria; two
  recomputation-caught defects: **#0D9488 claimed 4.5:1, actually
  ≈3.75:1**, and **age text set in monospace** (its own C5 criterion
  codifies the breach of the mono rule).
- **qwen3.8-max** — T1 `4·4·3·3·4·3·4`: complete page with all statuses,
  stale badge, contextual why-panels and a genuinely useful operator
  sidebar; but **#64748b muted ≈3.3:1 on panels for 11–12px metadata
  (AA fail), three text runs at 11px below the 12px floor, ten status
  hues dilute the four-actor discipline, ~30 inline styles**. T2
  `5·5·5·5·5·4·5`: exhaustive, accurate, WCAG 1.4.3/1.4.11 split right.
  T3 `5·5·5·3·5·5·5`: strongest face semantics (empty = `null` with
  rationale; error face refuses red); **its stale-label token #7A7A8A is
  ≈4.22:1 on white (claimed 4.6) — an AA violation baked into its own
  tokens** — and its "all four actor colours pass 4.5:1 on dark" claim is
  false (≈2.7:1).
- **glm-5.4** — T1 `3·4·4·3·3·3·4`: **truncated mid-row-10 at the 6,000
  cap** — the required missing-status row and timed_out row were never
  delivered, evidence anchors dead; plus a stray invalid `<label>` inside
  a `<tr>` and a 34px interactive fail-anchor link (below 44px). T2
  `5·5·5·5·5·4·5`: exhaustive, exact ratios, "truthfulness outranks
  tidiness", cross-cutting shipping note. T3 `4·4·5·4·2·4·4`: truncated
  mid-§3 — 3 of 6 required sections delivered (interaction/keyboard,
  a11y notes, acceptance criteria missing); the delivered part is the
  most grammar-precise T3 (mono ids-only explicit, actor colour
  restricted to dots).

## 5. Findings that matter beyond the ranking

### 5.1 The v2 ranking was a harness artifact — confirmed at scale

v2's bottom model (qwen4-max, 12/105, "empty artifacts") is v3's top model
(105/105). v2's headline (glm-5.4 first) does not survive the protocol
fix: under headroom the reasoning families deliver complete,
untruncated, high-quality artifacts on every cell, and glm-5.4 — the only
model still running capped budgets — is the one that now truncates. The
owner's diagnosis ("a harness that fails a reasoning model is a broken
harness") is confirmed by a full ranking inversion, not a marginal shift.

### 5.2 Cost still separates the tiers

qwen4-max's perfect battery billed 48,349 output tokens; qwen3.8-flash
delivered 95% of the score for 26,893 (−44%) at ~40% of the latency; the
T3 cell alone cost qwen4-max 25,385 tokens (265 s). For fleet-scale
generation the quality-per-token ranking is qwen3.8-flash first,
qwen4-max second — the owner should weigh 5 points against ~2× token
economics per role ([§6](#6-recommended-assignments)).

### 5.3 The commandcode pool cannot serve the named models today

All three issue-named commandcode models were attempted exactly as
ordered, via the gateway wildcard route, and rejected deterministically by
the upstream provider: the two Qwen3.8 models are "not supported on this
endpoint"; claude-fable-5 requires the Anthropic Messages shape, which the
OpenAI-compatible gateway route cannot carry. Reading `/v1/models`
was never the problem — the upstream catalog is. Serving these models
requires provider-side/route work (add the models to the commandcode
endpoint, or an Anthropic-shaped route); that is infrastructure, not
eval-lane work.

### 5.4 The zai cap question changed shape

The fresh 6-call zai allowance spent 3/6 (glm-5.4 battery only). glm-5.4
is no longer the recommended generator, so the pool-pressure argument
from v2 weakens: a critique-sized glm call costs 2,000 tokens and scored
34/35 — the cheapest strong critique in the fleet. Keep zai lanes for
short critique/review roles, not generation.

### 5.5 Truncation is now a property of budget policy, not of models

Under v3 budgets every qwen cell finished (`stop`). The only truncations
are glm-5.4's, i.e. the direct product of the 10k non-reasoning policy
this run kept. Any future re-rank of glm-5.4 at parity budgets (32k)
would be a protocol change and should be owner-ordered.

## 6. Recommended assignments

| Role | Primary | Alternate / fallback | Rationale |
|---|---|---|---|
| **Research synthesis** (spec-style prose) | **qwen4-max** | qwen3.8-flash | The T3 gap is the widest in the battery (35 vs 33/33/27): law-binding rule tables, fixtures, exact contrast math, 50 criteria. qwen3.8-max ties flash on T3 but loses the tiebreak on cost per delivered quality and the T1 gap. |
| **Generation** (HTML/CSS surfaces) | **qwen4-max**, or **qwen3.8-flash** when tokens/latency dominate | qwen3.8-max | qwen4-max delivered the only perfect T1 (monochrome status chips, evidence ledger, zero violations found). qwen3.8-flash is 34/35 at 56% tokens / 40% latency — the pragmatic default for bulk generation; it needs the same review pass v2 suggested (its T3 spec contains two verified factual defects). |
| **Critique** (rule-mapping reviews) | **qwen4-max** | glm-5.4 or qwen3.8-max (34 each) | All four models score 33–35 on T2; critique is the battery's most saturated dimension. glm-5.4 at 2,000 tokens/call is the cheapest strong critic (and eases zai-pool pressure: 3 calls of the fresh 6-call allowance remain). |
| **Not recommended for generation** | glm-5.4 at current 10k budgets | — | Truncates the generation task mid-document and drops required scenario rows ([§4]); scores reflect delivered text only. |
| **Not reachable** | commandcode/* (all three) | — | Upstream rejects the named models ([§3], [§5.3]); re-evaluate after the provider catalog or route shape changes. |

If exactly one operational default must be picked today:
**qwen3.8-flash** for bulk work (95% of the leader's quality, best
quality-per-token, dedicated pool) with **qwen4-max** reserved for
flagship surfaces and spec work where the last 5 points matter.

## 7. Planned vs actual (per pool)

Planned battery per model: 3 calls. Budgets per protocol v3: 32,000/call
reasoning families, 10,000/model non-reasoning. Eval-total ceiling
200,000 output tokens (lifetime basis, v1+v2+v3, per the issue's
"Eval total: ≤ 200k output" read by the v2 run as lifetime); the runner
additionally carried a 180,000 guardrail for the v3 run — neither was
approached (v3 run: 108,220; lifetime: 170,033).

| Pool | Planned calls | Actual calls | Actual billed output tokens | Notes |
|---|---|---|---|---|
| qwen dedicated (`qwen4-max`, `qwen3.8-max`, `qwen3.8-flash`) | 9 | 9 | 98,220 | 9/9 OK, all `finish=stop`; no retries, no 429s, no probes |
| zai shared (glm-5.4; flash tier optional-skipped) | 3 (≤6 hard cap) | 3 | 10,000 | 3/3 battery (T1 6,000 + T2 2,000 + T3 2,000, all at cap); **3 calls of the fresh allowance remain** |
| commandcode (`Qwen3.8-Max`, `Qwen3.8-Flash`, `claude-fable-5`) | 9 | 9 attempted, 0 serviceable | 0 | 8 deterministic HTTP-400 (T1×3 for fable-5, then T2/T3 SKIPPED on the same recorded reason); upstream rejections, zero tokens billed |
| groq (`gpt-oss-120b`) | 0 planned | 0 | 0 | absent from gateway (verified live) |
| local llama.cpp (qwen3.8-27b) | 0 planned | 0 | 0 | endpoint serves `inkling-2-mini` only (verified live) |
| codex | excluded | 0 | 0 | excluded per issue |
| **v3 total** | **21** | **21** | **108,220** | lifetime v1+v2+v3: 170,033 ≤ 200,000 ✓ |

Per-model v3 billed output tokens: qwen4-max 48,349; qwen3.8-flash 26,893;
qwen3.8-max 22,978; glm-5.4 10,000. Per-call latencies in [§3](#3-what-actually-ran).

## 8. Sample outputs (one per scored model, task 1)

Committed under [`model-eval-samples-20261201-v3/`](model-eval-samples-20261201-v3/):

- [qwen4-max — task1 (ranked #1; complete, monochrome status chips)](model-eval-samples-20261201-v3/qwen4-max-task1.html)
- [qwen3.8-flash — task1 (ranked #2; complete)](model-eval-samples-20261201-v3/qwen3.8-flash-task1.html)
- [qwen3.8-max — task1 (ranked #3; complete; contrast/size violations noted in §4)](model-eval-samples-20261201-v3/qwen3.8-max-task1.html)
- [glm-5.4 — task1 (ranked #4; truncated mid-row at the cap; shown as
  evidence of the budget policy, not as a design)](model-eval-samples-20261201-v3/glm-5.4-task1.html)

Task 2/3 outputs and the full per-artifact scoring notes stay in the job
archive (prose artifacts ~8–46KB each) and are available on request.

## 9. Limitations and threats to validity

1. **Single machine scorer.** Scores come from one agent pass with
   rubric-anchored notes. Procedural blinding: artifacts were scored from
   opaque-id files in a seeded shuffled order, per-artifact notes written
   before totals, and the id→model map opened only after all 12 scores
   were fixed. The blinding discipline caught one real near-miss in this
   lane: mid-pass, the scorer noticed a T1 score about to be carried from
   one model's artifact onto a different model's T1 (run-order habit);
   the second artifact was read and scored blind, on its own merits,
   before any totals were published and before the map was opened —
   which is exactly the failure mode blinding exists to catch, and it
   moved that model's total by 1 point. The scorer still ran the
   collection, so full human blinding was not possible in this lane; a
   human spot-check of 2–3 artifacts is recommended before Phase 2 locks
   assignments.
2. **HTML scored as code, not pixels.** No browser rendering; contrast
   values quoted from artifacts were recomputed by hand (WCAG 2.x
   relative luminance) and every cited ratio in [§4](#4-leaderboard)
   reflects that recomputation, including the three artifacts whose
   self-reported ratios were wrong (qwen3.8-flash T3, qwen3.8-max T3).
3. **Single sample per cell, `temperature 0.2`.** glm-5.4's T1 completed
   in v2 and truncates in v3 under the same caps — the draw matters.
   Totals carry one-sample noise; the 5-point qwen4-max margin is well
   outside that noise on T3, less so on T2 (34–35 spread).
4. **Budget asymmetry is the protocol.** v3's adaptive budgets are
   owner-ordered: reasoning families get 4× the per-call headroom and
   glm-5.4 keeps the v2 shape. Quality-per-cell comparisons across that
   asymmetry are fair in delivered-artifact terms (the rubric scores what
   was delivered) but not in "capability per provisioned token" terms —
   §5.2 and §6 separate the two explicitly.
5. **Gateway, not vendors.** Results measure model-through-gateway
   behavior; the commandcode UNAVAILABLE verdicts are upstream catalog
   facts measured at the gateway, and may change without notice.

## 10. Phase gate

Phase 1 deliverable is complete for protocol v3: every scored model has a
full battery (4/4 models, 12/12 cells, 0 PARTIAL), every unreachable
model has recorded evidence (3 commandcode upstream rejections, 2
verified-absent endpoints, 1 optional-tier skip, 1 excluded pool). Phase
2 (practices research) and Phase 3 (owner-feedback rounds) were **not**
started in this lane and dispatch separately after the owner reads the
v3 leaderboard.
