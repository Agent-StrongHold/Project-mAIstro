# Model eval — which models are best at UI design (Phase 1 leaderboard)

**Kind:** research evidence record for owner selection, produced for
[#2619](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2619)
(UI-RESEARCH Phase 1). It decides nothing by itself: the owner picks the
model assignments for Phase 2/3 from the leaderboard in [§4](#4-leaderboard)
and the recommendation in [§6](#6-recommended-assignments). No production
code is changed by this document. Companion artifacts:
[ui-options-catalog-20261130.md](ui-options-catalog-20261130.md) (round 1,
produced without this eval — round 2 regenerates with the winning model).

## 1. Mission and scope

Identical UI-design prompt battery across every reachable model in the fleet
pools, blind-scored, output = leaderboard + recommended model assignments
(research synthesis / generation / critique). This phase gates Phase 2
(practices research) and Phase 3 (owner-feedback rounds); neither was started
in this lane.

## 2. Method

### 2.1 Battery (identical prompts, no hint differences)

Three tasks, byte-identical prompt text for every model (kept with the job
artifacts; the grammar and floors embedded in the prompts are sourced from
[ui-options-catalog-20261130.md §2](ui-options-catalog-20261130.md), which
cites ADR-091626-ba4f, the accessibility standards and shipped-surface-truth;
canonical statuses from `packages/maistro-core/src/maistro/runs/model.py`):

1. **Generate** — dense operator-console fleet run-overview as a single-file
   HTML/CSS page: canonical status chips (`created/queued/running/waiting/
   paused` + terminals), ages on every wait, node progress, failed-attempt
   anchoring, why-panels, four state faces, mock rows covering every status
   including one missing status and one stale read.
2. **Critique** — a flawed real maistro screen description (the `/dag-runs`
   list: 10px gray id/timestamp/events only, no status column, null status
   rendered as green "OK", unlabeled stale "running", error-as-empty,
   infinite spinner, 24px unnamed destructive control, `:focus{outline:none}`,
   fixed 980px, 5s polling shimmer) → identify status-truthfulness and
   accessibility violations, propose fixes ranked by severity.
3. **Spec** — prose requirement → component spec for a "wait badge + why
   panel" with typed data contract (missing-timestamp case), four state
   faces, design tokens, keyboard interaction, a11y notes, acceptance
   criteria.

### 2.2 Uniform protocol v2 (binding parameters, identical for every model)

- Route every call through the fleet gateway (OpenAI-compatible
  `/v1/chat/completions`). The issue names `http://litellm:4000/v1`; in the
  worker environment the hostname `litellm` does not resolve, and the same
  gateway container (`maistro-litellm`) is published at
  `http://127.0.0.1:4000` — all calls went there (docker port map verified).
- Router key read at runtime from the staging env (`LITELLM_MASTER_KEY`),
  never printed, never persisted in this document.
- `temperature 0.2`; `reasoning_effort low`; per-call output caps 6000 (T1) /
  2000 (T2) / 2000 (T3) = 10,000 per model = the issue's per-model ceiling.
- Serial per pool. 429/rate-limit rule: pause pool, mark PARTIAL (never
  triggered — no 429 occurred).

**Protocol v1 was discarded and is disclosed here.** v1 used caps
4500/2500/2500 with no reasoning-effort control; the two reasoning-model
families converted the entire per-call budget into reasoning tokens and
returned **zero visible text** on 5 of 6 qwen4-max cells (and glm-5.4 T1).
That measured the harness, not the models, so no v1 artifact was scored;
logs are retained in the job archive. v2 was re-run for all four models
under the parameters above (zai pool cost: 3 + 3 = 6 calls, exactly the
hard cap — see [§7](#7-planned-vs-actual-per-pool)).

### 2.3 Fleet availability (named in the issue vs reachable)

| Issue-named model | Gateway id checked | Result |
|---|---|---|
| glm-5.4 (zai) | `glm-5.4` | reachable — full battery |
| glm-5.3-flash (zai, optional tier) | `glm-5.3-flash` | reachable — **skipped**: shared-pool 6-call cap spent on glm-5.4 (issue: "rank glm-5.4 only; flash tier optional") |
| qwen4-max (dedicated) | `qwen4-max` | reachable — full battery |
| qwen3.8-max (dedicated) | `qwen3.8-max` | reachable — 2/3 tasks (T1 gateway timeout ×3 → PARTIAL) |
| qwen3.8-flash (dedicated) | `qwen3.8-flash` | reachable — full battery |
| commandcode/Qwen3.8-Max | — | **UNAVAILABLE**: absent from gateway `/v1/models` |
| commandcode/Qwen3.8-Flash | — | **UNAVAILABLE**: absent from gateway `/v1/models` |
| commandcode/claude-fable-5 | — | **UNAVAILABLE**: absent from gateway `/v1/models` |
| groq gpt-oss-120b | — | **UNAVAILABLE**: absent (the groq pool exposes `groq/llama-3.3-70b-versatile`; not substituted — the issue names the model, not the pool) |
| local llama.cpp qwen3.8-27b | — | **UNAVAILABLE**: the only llama.cpp endpoint on this host (`127.0.0.1:11436`) serves alias `inkling-2-mini`, not qwen3.8-27b |
| codex pool | — | **EXCLUDED** per issue (weekly 88%) |

### 2.4 Scoring protocol and its honest limits

Rubric per task, 0–5 each (35 max): layout coherence · visual hierarchy ·
design-system consistency (maistro grammar: four actor colours, ages on
every wait, why-panels, 12px floor) · accessibility (WCAG AA, 320px floor) ·
constraint adherence · code/writing quality · aesthetic judgment. For prose
tasks, "design-system consistency" scores how well the artifact
operationalizes the grammar, and "code quality" scores precision.

Artifacts were collected under opaque ids, scored in a seeded shuffled
order, per-artifact notes written before totals, and the id→model mapping
opened only after scores were fixed. **Limits that a reader must weigh:**
the scorer was a single agent that had also run the collection (it had seen
the run-order log, so ids were not truly unknown — full human blinding was
not possible in this lane); HTML was scored as code and never
browser-rendered; contrast ratios were hand-computed. These are recorded as
threats to validity in [§9](#9-limitations-and-threats-to-validity) — a
human spot-check pass is cheap and recommended before Phase 2 relies on the
ranking.

## 3. What was actually run (calls and outputs)

11 of 12 battery cells produced visible output; 1 cell is PARTIAL.

- qwen4-max: 3/3 calls OK; T2/T3 returned **zero visible chars** (the whole
  identical budget went to reasoning; `finish_reason=length`). T1 = 4,813
  chars, truncated mid-`<style>`.
- qwen3.8-max: T1 failed 3× (gateway request timeout — LiteLLM per-deployment
  120s, 3 internal attempts ≈ 366s wall each); T2/T3 OK (finish=length,
  truncated at cap).
- qwen3.8-flash: 3/3 OK (finish=length each; T1 delivered ~18.5k chars of
  visible text within the same cap).
- glm-5.4: 3/3 OK; T1 **completed** (`finish_reason=stop`, 17,846 chars),
  T2 complete, T3 truncated at cap.

## 4. Leaderboard

Scores are raw sums of delivered tasks; no normalization for PARTIAL —
read qwen3.8-max's total as "51 of the 70 points it could contest".

| Rank | Model | T1 Generate /35 | T2 Critique /35 | T3 Spec /35 | Total /105 | Battery status | Cost notes |
|---|---|---|---|---|---|---|---|
| 1 | **glm-5.4** | 27 | 33 | 29 | **89** | complete | 9,569 output tokens; only model to finish T1 inside the uniform cap |
| 2 | **qwen3.8-flash** | 25 | 29 | 26 | **80** | complete | 15,665 output tokens billed — **exceeds the 10k plan** because the router bills reasoning past the cap (visible text within caps); fastest and cheapest per completed call |
| 3 | **qwen3.8-max** | PARTIAL | 27 | 24 | 51/70 delivered | PARTIAL (T1 gateway timeout ×3) | 7,462 output tokens over 2 tasks; strong when it completes |
| 4 | **qwen4-max** | 12 | 0 | 0 | **12** | complete-but-empty | billed exactly 10,000 output tokens; visible text only on T1 (truncated) |

Per-dimension detail (score `d1·d2·d3·d4·d5·d6·d7`, order = rubric order):

- glm-5.4 — T1 `5·5·5·4·5·4·4`: complete document; four actor colours with
  legend; literal statuses; "Status not recorded" chip; stale read labeled;
  ages phrased "on this wait"; why-panels citing decider + evidence link;
  failed-attempt anchor with evidence; four faces; 44px controls;
  `:focus-visible`; sr caption + thead collapse at 640px; nothing animates.
  T2 `5·5·5·5·4·5·4`: every planted violation found, correct rule mapping,
  quantified contrast guidance, explicit ranking logic, "green is a safety
  signal" harm framing. T3 `4·4·5·5·3·4·4`: null-timestamp as first-class
  contract, "the evidence slot never silently disappears", colour never the
  sole signal, enumerated contrast pairs, 320px bottom-sheet; acceptance
  criteria section cut by the cap.
- qwen3.8-flash — T1 `4·4·3·3·3·4·4`: nearly complete page with faces, why
  panels, failed anchors, responsive cards; 11px labels below the 12px
  floor, no missing-status row (scenario miss), 8 status hues dilute the
  one-accent/four-actor discipline, borderline dim-label contrast. T2
  `5·4·4·5·3·4·4`: best severity framing (tiered: active misinformation vs
  blocking a11y); one factual slip (#9aa0a6 called 3.5:1; ≈2.8:1 actual);
  Part 2 truncated before fixes 8–9. T3 `4·4·4·4·2·4·4`: strongest data
  contract (typed fields incl. future/malformed timestamp guards); delivered
  2.5 of 6 required sections.
- qwen3.8-max — T2 `4·4·5·5·4·5·4`: exhaustive violation tables with
  hand-computed ratios and per-fix severity rationale; truncated mid-fixes.
  T3 `4·4·4·3·2·4·3`: good anatomy + per-token contrast column; keyboard and
  acceptance-criteria sections never reached. T1: three consecutive gateway
  timeouts at identical parameters.
- qwen4-max — T1 `1·1·2·2·1·3·2`: disciplined token CSS (actor-colour vars,
  neutral "never inferred" chips, skip link) but no body markup, no rows, no
  faces — truncated mid-`<style>`. T2/T3: empty artifacts (0 chars).

## 5. Findings that matter beyond the ranking

1. **Reasoning budget behavior is now the decisive UI-eval variable.** Under
   identical prompts, identical caps and identical `reasoning_effort`, the
   four models split into "delivers visible output within budget"
   (glm-5.4, qwen3.8-flash) and "converts budget into invisible reasoning"
   (qwen4-max everywhere; qwen3.8-max on long tasks). A fleet consumer that
   cannot see reasoning tokens gets nothing from the second group on
   generation-sized tasks.
2. **The 10k/model output plan is not enforceable client-side for flash-tier
   qwen on this gateway**: billed completion tokens exceeded the cap
   (15,665 for qwen3.8-flash) because reasoning is billed past
   `max_tokens`. Budget owners should plan by billed tokens, not requested
   caps.
3. **Gateway request timeout (≈120s ×3) is the binding constraint for
   qwen3.8-max on generation-sized tasks.** Three attempts at identical
   parameters timed out; the same model completed T2 in 106s. Either short
   tasks or a longer `request_timeout` for that deployment (an
   infrastructure change, not requested here).
4. **The zai shared-pool cap is exhausted by this eval** (6/6 calls). Any
   Phase 2/3 assignment that routes glm-5.4 needs the owner to raise the
   cap or accept pool starvation for fleet lanes that share it.

## 6. Recommended assignments

| Role | Primary | Alternate / fallback | Rationale |
|---|---|---|---|
| **Generation** (HTML/CSS surfaces) | glm-5.4 | qwen3.8-flash | Only glm-5.4 finished the generation task inside the uniform budget with full grammar compliance; qwen3.8-flash delivered ~18.5k chars of usable page but breaches the 12px floor and misses scenario rows — usable with a review pass. **Caveat:** glm-5.4 sits on the shared zai pool whose 6-call cap this eval exhausted (§5.4); until the owner raises it, qwen3.8-flash on the dedicated qwen pool is the operational default. |
| **Critique** (rule-mapping reviews) | glm-5.4 | qwen3.8-flash | glm-5.4 scored the only near-ceiling critique (33/35). qwen3.8-flash (29/35) is a credible second-opinion pass and runs on the dedicated pool. |
| **Research synthesis** (spec-style prose) | glm-5.4 | qwen3.8-flash | Same order as critique (29 vs 26), same pool caveat. |
| **Not recommended** | qwen4-max (any role, current gateway posture) | — | Returns empty/truncated artifacts under uniform budgets (§4). | 
| **Not recommended for long outputs** | qwen3.8-max | — | Generation-sized tasks hit the gateway timeout ×3; keep to short-task roles if used at all. |

If the owner keeps pool economics as-is (zai cap exhausted), the practical
assignment until caps change is: generation + critique + synthesis all on
**qwen3.8-flash**, with a mandatory human review pass against the maistro
grammar (12px floor, missing-status row, status-colour restraint).

## 7. Planned vs actual (per pool)

Planned battery per model: 3 calls (T1/T2/T3), 10,000 output tokens.
Planned total: 12 calls / 40,000 output tokens (≤ 200k). "Calls" = every
request to the pool, including probes and discarded-protocol calls.

| Pool | Planned calls | Actual calls | Planned output tokens | Actual output tokens (billed) | Notes |
|---|---|---|---|---|---|
| qwen dedicated (`qwen4-max`, `qwen3.8-max`, `qwen3.8-flash`) | 9 | 17 | 30,000 | 33,244 | 9 battery v2 + 1 retry + 3 probes + 1 smoke + 3 v1 calls (discarded protocol, timed out, 0 tokens billed). Overage vs plan driven by qwen3.8-flash reasoning billed past caps (15,665 vs 10,000 planned) plus probes/smoke (117). |
| zai shared (`glm-5.4`; `glm-5.3-flash` optional) | 3 (≤6 hard cap) | **6** | ≤10,000 for the scored battery (rank-only lane) | 19,069 | 3 v1 calls (discarded protocol) + 3 v2 calls (scored): 9,500 + 9,569. **Cap fully consumed; 0 calls of headroom left for fleet lanes.** |
| commandcode | 0 planned (named models unavailable) | 0 | 0 | 0 | `Qwen3.8-Max`/`Qwen3.8-Flash`/`claude-fable-5` absent from gateway. |
| groq | 0 planned (`gpt-oss-120b` unavailable) | 0 | 0 | 0 | Not substituted with the pool's `llama-3.3-70b-versatile`. |
| local llama.cpp | 0 planned (qwen3.8-27b endpoint unknown) | 0 | 0 | 0 | Endpoint exists but serves `inkling-2-mini` — marked UNAVAILABLE per issue. |
| codex | excluded | 0 | 0 | 0 | Excluded per issue (weekly 88%). |
| **Total** | 12 (≤200k tokens) | **23** | ≤40,000 battery | **61,813** | 19,000 v1 battery (discarded) + 42,696 v2 battery + 117 probes/smoke. Within the 200k ceiling. |

Per-model lifetime billed output tokens: qwen4-max 19,516 (9,500 v1-discarded + 10,000 v2-scored + 16 probe); qwen3.8-flash 15,734 (15,665 v2 + 30 probe + 39 smoke); qwen3.8-max 7,494 (7,462 v2 over 2 tasks + 32 probe); glm-5.4 19,069 (9,500 v1-discarded + 9,569 v2). §4 cost-note figures are scored-battery only.

## 8. Sample outputs (one per model, task 1)

Committed under [`model-eval-samples-20261201/`](model-eval-samples-20261201/):

- [glm-5.4 — task1 (complete, ranked #1)](model-eval-samples-20261201/glm-5.4-task1.html)
- [qwen3.8-flash — task1 (nearly complete)](model-eval-samples-20261201/qwen3.8-flash-task1.html)
- [qwen4-max — task1 (truncated mid-CSS; shown as evidence of the budget
  failure, not as a design)](model-eval-samples-20261201/qwen4-max-task1.html)
- qwen3.8-max — no task1 sample: PARTIAL (gateway timeout ×3).

Task 2/3 outputs and the discarded v1 artifacts stay in the job archive
(not committed — prose reviews, ~30KB) and are available on request.

## 9. Limitations and threats to validity

1. **Single machine scorer.** Scores come from one agent pass with
   rubric-anchored notes; the same agent ran collection, so collection-time
   blinding was imperfect (ids were opaque, but the run-order log was seen).
   A human spot-check of 2–3 artifacts is recommended before Phase 2 locks
   assignments.
2. **HTML scored as code, not pixels.** No browser rendering, no
   screenshot comparison, no viewport walkthrough; contrast was computed by
   hand, not measured from rendered pixels.
3. **Single sample per cell.** One prompt per task per model, `temperature
   0.2`: no variance estimate. A model can win a cell on a lucky draw.
4. **Truncation interacts with scoring.** Identical caps treat models
   uniformly, but long-form writers (qwen3.8-flash) lose points for cuts
   that tighter writers avoid; totals understate output *quality per
   delivered token* for verbose models.
5. **Gateway, not vendors.** Results measure model-through-gateway behavior
   (timeouts, token accounting) as well as raw capability; the qwen3.8-max
   PARTIAL is gateway-caused, not capability-caused.
6. **Reasoning-effort control is protocol-level.** `reasoning_effort low`
   is applied uniformly, but models implement it differently; it is part of
   the measured system, same as the gateway would run it in production.

## 10. Phase gate

Phase 1 deliverable complete for every reachable named model (5 named
models reachable in full or part, 4 scored, all others explicitly
UNAVAILABLE/EXCLUDED above). Phase 2 (practices research) and Phase 3
(owner-feedback rounds) were **not** started in this lane and dispatch
separately after the owner reads the leaderboard.
