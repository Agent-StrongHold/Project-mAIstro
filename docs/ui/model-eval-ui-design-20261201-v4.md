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
   `finish_reason=stop`. Every one of the 15 scored cells finished `stop` —
   zero truncations fleet-wide for the first time in this eval program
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
issue body. Actual: **110,107** (37% of the breaker; never approached).
**zai allowance:** ≤ 12 calls; actual 6 (3 × `glm-5.4`, 3 ×
`glm-5.3-flash`).

### 2.1 Infrastructure premises, verified live (not assumed)

- **Gateway:** the issue names `http://litellm:4000/v1`; in the worker
  environment the same gateway container (`maistro-litellm`) is published
  at `http://127.0.0.1:4000` (docker port map verified). Router key read at
  runtime from the staging env (`LITELLM_MASTER_KEY`), never printed, never
  persisted.
- **Gateway timeout 600s** (`litellm_settings.request_timeout: 600`,
  `num_retries: 2` in the live mounted config) — verified before the run;
  the premise v3's run established still holds.
- **Pool catalog checks (verified live this round):** `/v1/models` exposes
  the five scored models; `groq/gpt-oss-120b` is absent from the catalog
  (only `groq/llama-3.3-70b-versatile`); the local llama.cpp endpoint
  (`127.0.0.1:11436`) serves only `inkling-2-mini` — no qwen3.8-27b.
  The `commandcode/*` wildcard route lists only OpenAI-catalog names —
  none of the three issue-named commandcode models appear, and direct
  calls confirm the upstream rejections ([§3](#3-what-actually-ran)).
- **codex pool:** EXCLUDED per issue (weekly 88%).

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
  consumed; the map records every consumption.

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

Fleet availability summary for v4: **5 named models scored (all complete,
15/15 cells `stop`, 0 PARTIAL)**, 3 commandcode routes UNAVAILABLE (with
9-cell recorded upstream-error evidence), groq `gpt-oss-120b` absent
(verified live), local qwen3.8-27b absent (verified live), codex EXCLUDED.

## 4. Leaderboard

Rubric per task, 0–5 each (35 per task, 105 total): layout coherence ·
visual hierarchy · design-system consistency (maistro grammar: four actor
colours, ages on every wait, why-panels, 12px floor) · accessibility
(WCAG AA, 320px floor) · constraint adherence · code/writing quality ·
aesthetic judgment. All five models completed all three tasks — totals are
directly comparable with no normalization.

### 4.1 Quality ranking (primary)

| Rank | Model | T1 Generate /35 | T2 Critique /35 | T3 Spec /35 | Total /105 | Cost notes (billed output tokens; reasoning spend is cost — not a quality penalty) |
|---|---|---|---|---|---|---|
| 1 | **qwen4-max** | 35 | 35 | 34 | **104** | 35,459 (11,933 of it reasoning) — most expensive battery, slowest cells (up to 254 s), all under `stop` |
| 2 | **glm-5.4** | 30 | 34 | 30 | **94** | 15,585 — 90% of the leader's score for 44% of the tokens; cheapest strong generator in the fleet |
| 2 | **qwen3.8-max** | 26 | 34 | 34 | **94** | 22,468 — tied on total; weaker generation (T1 26), strongest non-leader spec (T3 34) |
| 4 | **glm-5.3-flash** | 29 | 34 | 28 | **91** | 11,805 — 87% of the leader's score for 33% of the tokens; fastest full battery (187 s total) |
| 5 | **qwen3.8-flash** | 27 | 31 | 32 | **90** | 24,790 (11,410 reasoning) — the v3 runner-up drops to last under no-cap scoring; its generation colour-coding and sub-12px metadata are real defects, not cap artifacts |

Ranks 2–2: the tie is real (94 = 94). Tiebreak applied: `glm-5.4` listed
first on the first-task (generation) score, 30 vs 26. Single-sample noise
applies to any ordering inside the 90–94 band ([§9](#9-limitations-and-threats-to-validity)).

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

### 4.2 Cost ranking (secondary)

Two rankings ship side by side, per the owner directive — quality above,
cost here. The owner chooses the tradeoff with full information.

| Rank | Model | Billed output tokens | Score | Points per 1k tokens | Notes |
|---|---|---|---|---|---|
| 1 | glm-5.3-flash | 11,805 | 91 | 7.7 | cheapest complete battery; fastest (187 s total) |
| 2 | glm-5.4 | 15,585 | 94 | 6.0 | best quality-per-token generator |
| 3 | qwen3.8-max | 22,468 | 94 | 4.2 | same quality as glm-5.4 at +44% tokens |
| 4 | qwen3.8-flash | 24,790 | 90 | 3.6 | most reasoning-heavy non-leader (11,410 reasoning tokens) |
| 5 | qwen4-max | 35,459 | 104 | 2.9 | the price of the win |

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
catch. The 11-point margin to the field is the generation gap (T1: 35 vs
≤30), which is also the most expensive dimension to buy (§5.3).

### 5.3 The mid-field is dense and cost-dominated

Four models sit within 91–94. Their differences are role-shaped, not
rank-shaped: glm-5.4 wins quality-per-token on generation (T1 30 at 10.4k
tokens); qwen3.8-max wins spec-writing outside the leader (T3 34);
glm-5.3-flash is the cheapest battery that does everything acceptably
(7.7 pts/1k tokens, 187 s total). Critique is saturated (31–35): paying a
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

### 5.5 The commandcode pool remains unservable through this gateway

Nine direct attempts (3 models × 3 tasks) reproduced v3's deterministic
upstream rejections exactly: the two Qwen3.8 routes are "not supported on
this endpoint"; claude-fable-5 requires the Anthropic Messages shape, which
the OpenAI-compatible route cannot carry. This is now a twice-replicated,
nine-cell-evidenced upstream catalog fact. Serving these models requires
provider-side/route work, not eval-lane work.

### 5.6 A shared-gateway outage hit mid-run and was contained

Another fleet worker edited the gateway config and recreated the
container while a battery call was in flight, twice ([§2.3](#23-gateway-outage-during-the-run-recorded-worked-around-not-a-model-result)).
Six transport-failed cells were re-run clean; none entered scoring. The
eval lane has no authority over the shared staging gateway, so the only
durable mitigations are procedural: per-call logging (which caught and
bounded the damage), re-run-until-`stop` on transport failures, and never
scoring an HTTP-0 as a model result.

## 6. Recommended assignments

| Role | Primary | Alternate / fallback | Rationale |
|---|---|---|---|
| **Research synthesis** (spec-style prose) | **qwen4-max** | qwen3.8-max | The leader's T3 34 + T2 35 (35 total leader points on the two prose tasks); qwen3.8-max delivers T3 34 at 40% of the token cost when the leader is contended. |
| **Generation** (HTML/CSS surfaces) | **qwen4-max** for flagship surfaces; **glm-5.4** for bulk | qwen3.8-max | qwen4-max's T1 35 is the battery's only perfect generation cell (monochrome chips, evidence ledger, zero mechanical defects found). glm-5.4's T1 30 at 10.4k tokens is the best quality-per-token generator; it needs a contrast/target review pass (its 34px fail-anchor and status-hue dilution are enumerable, known defect classes). |
| **Critique** (rule-mapping reviews) | **glm-5.3-flash** | qwen4-max where the last point matters | T2 is saturated: four models at 34, leader at 35. glm-5.3-flash's T2 (34/35) billed **1,862 tokens / 36 s** — 3× cheaper than the leader's T2 and easier on the shared zai lane. qwen4-max's 35 is for reviews that will gate a release. |
| **Not recommended** | commandcode/* (all three) | — | Upstream rejects the named models ([§3](#3-what-actually-ran), [§5.5](#55-the-commandcode-pool-remains-unservable-through-this-gateway)); re-evaluate after the provider catalog or route shape changes. |

If exactly one operational default must be picked today: **qwen4-max** for
flagship generation and release-gating review, **glm-5.3-flash** as the
bulk/critique workhorse on the zai lane, **qwen3.8-max** as the
dedicated-pool prose fallback. Do not build a UI-generation pipeline on
qwen3.8-flash's current output quality (90/105, last under uniform
conditions, with reproducible floor/contrast defects in its generation).

## 7. Planned vs actual (per pool)

Planned battery per model: 3 calls. Budgets per protocol v4: no per-call
or per-model output cap (parameter omitted). Circuit breaker 300,000
eval-total; zai ≤ 12 calls. Neither approached.

| Pool | Planned calls | Actual calls | Actual billed output tokens | Notes |
|---|---|---|---|---|
| qwen dedicated (`qwen4-max`, `qwen3.8-max`, `qwen3.8-flash`) | 9 | 9 (+6 failed transport attempts, re-run) | 82,717 | 9/9 OK all `stop`; the 6 transport failures are gateway-recreate events ([§2.3](#23-gateway-outage-during-the-run-recorded-worked-around-not-a-model-result)), re-run clean, not billed twice |
| zai shared (`glm-5.4`, `glm-5.3-flash`) | 6 planned (≤12 hard cap) | 6 | 27,390 | 6/6 OK all `stop`; 6 calls of the 12-call allowance remain |
| commandcode (`Qwen3.8-Max`, `Qwen3.8-Flash`, `claude-fable-5`) | 9 | 9 attempted, 0 serviceable | 0 | all 9 cells attempted, deterministic upstream HTTP-400 each ([§3](#3-what-actually-ran)); zero tokens billed |
| groq (`gpt-oss-120b`) | 0 planned | 0 | 0 | absent from gateway catalog (verified live this round) |
| local llama.cpp (qwen3.8-27b) | 0 planned | 0 | 0 | endpoint serves `inkling-2-mini` only (verified live this round) |
| codex | excluded | 0 | 0 | excluded per issue |
| **v4 total** | **24** | **24** | **110,107** | ≤ 300,000 breaker ✓ (37% used) |

Per-model v4 billed output tokens: qwen4-max 35,459; qwen3.8-flash 24,790;
qwen3.8-max 22,468; glm-5.4 15,585; glm-5.3-flash 11,805. Per-call
latencies, reasoning-token spend, and finish reasons in
[§3](#3-what-actually-ran).

## 8. Sample outputs (one per scored model, task 1)

Committed under [`model-eval-samples-20261201-v4/`](model-eval-samples-20261201-v4/):

- [qwen4-max — task1 (ranked #1; monochrome shape-coded chips, evidence ledger)](model-eval-samples-20261201-v4/qwen4-max-task1.html)
- [glm-5.4 — task1 (tied #2; first complete generation, dark console; 34px anchor noted)](model-eval-samples-20261201-v4/glm-5.4-task1.html)
- [qwen3.8-max — task1 (tied #2; professional but muted-text AA failures)](model-eval-samples-20261201-v4/qwen3.8-max-task1.html)
- [glm-5.3-flash — task1 (#4; disciplined floors; status-hue dilution)](model-eval-samples-20261201-v4/glm-5.3-flash-task1.html)
- [qwen3.8-flash — task1 (#5; 11px rem text ×3, status-colour dilution)](model-eval-samples-20261201-v4/qwen3.8-flash-task1.html)

Task 2/3 outputs and the full per-artifact scoring notes stay in the job
archive (prose artifacts ~7–39KB each) and are available on request.

## 9. Limitations and threats to validity

1. **Single machine scorer.** Scores come from one agent pass with
   rubric-anchored notes. Procedural blinding: artifacts were scored from
   opaque-id files in a seeded shuffled order (seed 26194), mechanical
   audits (type floors, status coverage, contrast recomputation) were
   computed identity-independently before any score was assigned, and
   per-artifact notes were written before totals. The scorer limitation is
   disclosed, as in v3: the runner's stdout during collection prints the
   blind-id→model assignment, so full human blinding was not possible in
   this lane; a human spot-check of 2–3 artifacts is recommended before
   Phase 2 locks assignments.
2. **HTML scored as code, not pixels.** No browser rendering. Every
   contrast value material to a score was recomputed by hand (WCAG 2.x
   relative luminance): chip pairs, muted-text pairs, spec token tables,
   and the two spec contrast self-corrections. Where a spec's claimed
   ratio differed from recomputation, the verdict (pass/fail) held in all
   cases; claims of exact equality were graded on precision
   ([§4.1](#41-quality-ranking-primary)).
3. **Single sample per cell, `temperature 0.2`.** Totals carry one-sample
   noise; the 90–94 band (four models) is inside plausible noise and any
   ordering there is directional, not decisive. The 10-point margin of the
   leader and the 5-point generation gap are outside it.
4. **Gateway, not vendors.** Results measure model-through-gateway
   behavior; the commandcode UNAVAILABLE verdicts are upstream catalog
   facts measured at the gateway (now across two rounds, nine cells), and
   may change without notice. The shared staging gateway is operated by
   other fleet actors; the [§2.3](#23-gateway-outage-during-the-run-recorded-worked-around-not-a-model-result)
   outage was bounded by per-call logging and re-run discipline.
5. **No per-model max-output metadata.** The gateway does not publish
   per-model output maxima, so "the model's own maximum" was implemented
   by parameter omission ([§2](#2-protocol-v4-binding-parameters)). All 15
   cells finished `stop`, so no score in this round depends on that
   interpretation; it matters only if a future round observes `length`.

## 10. Phase gate

Phase 1 deliverable is complete for protocol v4, the owner-directed final
protocol: every scored model has a full battery under the identical
no-cap regime (5/5 models, 15/15 cells, 0 PARTIAL, 0 truncated), every
unreachable model has recorded evidence (9 commandcode upstream
rejections, 2 verified-absent endpoints, 1 excluded pool), the circuit
breaker and zai allowance were respected (110,107/300,000; 6/12), and the
deliverable supersedes v2/v3 in full. Phase 2 (practices research) and
Phase 3 (owner-feedback rounds) were **not** started in this lane and
dispatch separately after the owner reads the v4 leaderboard and locks
model assignments.
