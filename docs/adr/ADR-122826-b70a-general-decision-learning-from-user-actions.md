---
id: ADR-122826-b70a
title: "Decision scoring and preference learning cover every user decision"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-28
accepted: 2026-12-28
history:
  - status: Proposed
    date: 2026-12-28
    reason: "Drafted at the owner's request to widen ADR-121626-ebe5 beyond model routing"
  - status: Accepted
    date: 2026-12-28
    reason: "Owner directed implementation of this design"
substrate:
  - maistro-engine#ADR-121626-ebe5
  - maistro-engine#ADR-068
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-121326-2861
implements: []
related:
  - maistro-engine#SPEC-121626-6522
  - maistro-engine#SPEC-121626-c4b4
  - maistro-engine#SPEC-121626-d7f3
  - maistro-engine#SPEC-121626-b26a
  - maistro-engine#ADR-057
  - maistro-engine#ADR-100126-a9c4
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/decisions/test_decision_engine.py
  - packages/maistro-core/tests/decisions/test_setup_cards.py
  - packages/maistro-server/tests/api/test_decisions_api.py
ac-modules:
  AC-1: maistro.decisions.engine
  AC-2: maistro.decisions.learning
  AC-3: maistro.decisions.learning
  AC-4: maistro.decisions.learning
  AC-5: maistro.decisions.engine
  AC-6: maistro.decisions.learning_store
  AC-7: maistro.decisions.setup_cards
  AC-8: maistro.decisions.engine
  AC-9: maistro_server.api.decisions
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122826-b70a: Decision scoring and preference learning cover every user decision

## Context

[ADR-121626-ebe5](ADR-121626-ebe5-discriminative-decision-engine-and-preference-learning.md)
introduced a single-pass decision scorer and per-user preference learning. That record and
the code built from it describe one use: choosing a coordinator or delegation model.

The owner's intent is broader. The agent should learn from what the user does with every
choice it makes for them. Replacing a widget the agent surfaced is a preference. Locking
one is approval. Editing a prompt and regenerating the response says the response missed.

The current implementation cannot carry that scope:

- `DecisionScorer.score` takes `RoutingCandidate` values, whose fields describe models, and
  `DecisionContext` carries routing features. `SidecarDecisionScorer` sends only model
  metadata and a few context fields.
- `DecisionFamily` is a closed enum of `coordinator_tier`, `delegation_model` and `noul`.
- Each user has one preference head. Feedback on any family other than `coordinator_tier`
  is stored and does not affect a choice.
- `FeedbackEvent` names an option but not the decision it answers, and decision records
  are kept only in process memory without the options that were considered.
- The refit in `maistro/decisions/refit.py` drops history. `prune_conflicts` keeps only the
  latest event per option, and a `not_this` event removes earlier events without being
  kept itself. The age decay applies a rate of 0.01 per second, so an event reaches the
  0.05 minimum weight after about five minutes. `run_nightly_refit_for_user` reads at most
  the latest 500 events, and `ridge_refit` makes one gradient pass where ADR-121626-ebe5
  calls for a ridge solve.
- The durable stores and the refit driver are not wired to any running service. The only
  running use is a shadow-mode coordinator in `packages/hive-conductor`.

The same engine is also the intended way to guide a new user through first-run setup on
CPU, before any external model provider is connected.

## Decision

This record extends ADR-121626-ebe5. Everything in that record that is not changed here
stays in force, including cache-sticky routing, the permissively licensed weights rule,
non-blocking scoring with a fallback, and policy dominance.

### 1. One general decision record

Every choice the agent makes on a user's behalf is recorded durably as a decision with:

- a stable decision id and an owner;
- a decision family, an open namespaced identifier such as `routing.coordinator`,
  `workshop.widget` or `setup.card`;
- the scope it was made in (Workspace and Project when present);
- a reference to the context the choice was made in;
- the options that were considered, the option chosen, its propensity and the reasons;
- whether and when the choice was shown to the user.

Candidates are generic options with an id, a description and features. The model
routing candidates in `maistro.decisions` become one family of that general form.

### 2. User responses attach to the decision they answer

Each user action that responds to an agent choice is recorded against that decision id.
The initial responses are:

| User action | Effect |
|---|---|
| Locks, pins or accepts a choice | Positive for the chosen option |
| Replaces a choice | Negative for the replaced option, positive for the replacement |
| Rejects or dismisses a choice | Negative for the chosen option |
| Edits the input and regenerates | Negative for the preceding response |
| Leaves a shown choice in place | Weak positive for the chosen option |

A family may define further responses, each with a declared sign and weight. Recording is
idempotent per action, so a retried request does not count twice.

### 3. Training uses the full history

Each refit trains on every retained response for that owner and family. Responses
accumulate: if a user left choices A and B alone on the first day, C on the second, and
rejected D on the third, the third day's training set holds A, B, C and D as four
examples. A later response on the same option is an additional example. It does not
delete earlier ones, and a negative response is always kept as a negative example.

- Any age weighting is expressed in days, is configurable per family, and keeps a floor
  so that older history still contributes.
- The 500-event read limit must not silently truncate the training set. If a bound is
  needed for cost, it is declared per family and recorded with the fitted head.
- The refit is a weighted ridge solve, as ADR-121626-ebe5 requires.
- This replaces the conflict pruning named in ADR-121626-ebe5 item 3.
- A user reset deletes that user's decision and response history along with their heads.
  Retention and deletion rules take precedence over the full-history rule.

### 4. Silence is weak approval

A choice the user saw and left in place enters the training set as a positive example.
Its weight is lower than the weight of an explicit response, keeping the 0.2 factor from
ADR-121626-ebe5 as the default. Most choices go untouched, and equal weight would mostly
teach the agent to repeat itself.

Silence counts only for a choice that was shown to the user and only after a settling
window declared by the family. An explicit response inside that window replaces the
silent example for that decision. Silence never satisfies a consent, approval or
authorization requirement. The persistent-agent rebuild design on #3196 says that silence
is not satisfaction; that wording should be narrowed to consent and authorization when it
lands.

### 5. A preference head per owner and family

Preferences are learned separately for each family. Feedback in one family does not move
another family's head unless a declared sharing rule allows it. The owner of a head
follows the ownership model of the persistent agent, so the design does not depend on the
current `user_id` key.

### 6. Learned preferences feed back to the agent

For choices among options, a frozen base scorer produces scores and the owner's head
adjusts them within the bounded range from ADR-121626-ebe5. For open-ended responses,
where there is no option list, the agent receives a compact summary of the preferences
learned from that owner's responses, or the response is described by features that a head
can score. Which representation each response family uses is settled in its implementing
spec.

### 7. Setup cards are a shared decision family

First-run setup guidance is a set of authored cards. Each card has a stable id, a short
description used for selection, the text shown to the user, and any setup action it
offers.

- Setup cards are shared content, available to every user of a deployment. They are not
  owned by an individual user.
- A small local decision model scores the candidate cards for the user's message and
  returns a probability for each. Candidates of this class are decision-model variants of
  Qwen at 4B parameters or fewer, starting at 0.8B. Selection that needs no free text
  runs on CPU.
- When one card clearly leads, it is shown. When several are close, the user chooses
  among them. When none fits, the setup menu is shown. The thresholds are set from
  measurement on setup questions.
- The user reads the authored card text. The selector does not generate instructions.
- Interactive families such as setup declare their own scoring timeout. The 100 ms
  routing budget does not apply to them. If the model is unavailable, plain search over
  the cards is the fallback.
- Fine-tuning the selector is optional and follows measurement of the untuned model.

The owner's personal head may adjust card selection for that owner. One user's responses
do not affect another user's results, including through any shared selector or prior,
unless that sharing is explicitly authorized.

### 8. Provider cards connect external models

A provider card is the way a user connects an external model provider during setup. The
credential field submits directly to `maistro-server`, which validates the credential,
stores it in the credential store, discovers the available models from the provider, and
lets the user choose which to allow. The user's confirmation creates the `model.chat`
Binding for the chosen scope.

Credentials never enter a decision record, a response, a prompt, conversation history or
logs. The setup selector learns only that a provider was connected.

#3332 and #3333 still own the question of what a default deployment authorizes for
`model.chat`. If local decision scoring is governed as a capability, its Binding is
limited to decision scoring.

### 9. Policy stays upstream

Policy, authorization and quota checks filter options before scoring. A learned
preference can change which permitted option is chosen and can never permit anything.
Exploration stays off for hard-gate decisions.

### 10. Placement

The decision record, scoring, preference stores, refit, setup card catalog and provider
connection logic live in `maistro-core`. `maistro-server` exposes them and runs the
refit on a single replica-safe schedule. mAIstro's Workshop (`packages/maistro-workshop`)
reports user responses and renders setup cards. The hive-conductor routes described in
SPEC-121626-d7f3 serve only as a checklist.

## Acceptance criteria

- [x] **AC-1** A new decision family can record decisions with generic options, and the
  record keeps the considered options, the choice and its propensity across restarts.
- [x] **AC-2** Lock, accept, replace, reject and regenerate responses attach to the decision they
  answer with the signs in section 2, and a retried response counts once.
- [x] **AC-3** Training uses every retained response for its owner and family, including
  repeated and negative responses on the same option and more than 500 responses,
  unless the family declares a bound recorded with the head.
- [x] **AC-4** A shown, untouched choice adds a positive example at lower weight than an
  explicit one; an unseen choice adds none, and an explicit response inside the settling
  window replaces it.
- [x] **AC-5** Responses in one family change later choices in that family for the same
  owner and change nothing for other families or other owners.
- [x] **AC-6** Reset removes the owner's decisions, responses and heads.
- [x] **AC-7** Every user can be offered the same setup cards, the selector returns only
  candidate cards or the fallback, and no credential appears in recorded decision data.
- [x] **AC-8** An option removed by policy is never chosen, whatever preference has been
  learned.
- [x] **AC-9** `maistro-server` serves setup cards and lets each caller see, respond to,
  inspect and reset only their own decisions and preferences.

## Initial implementation

- `maistro.decisions.engine.DecisionEngine` records decisions, responses and exposure,
  refits per-owner, per-family heads and summarizes them. `refit` and `ridge` replace
  conflict pruning and the single gradient pass for the existing routing heads too.
- History is stored in the existing `decision_feedback_events` and
  `decision_preference_heads` tables under a reserved key namespace
  (`maistro.persistence.pg_decision_learning`). Silent examples are derived from the
  stored exposure time and are not written separately.
- The text given to a scorer is never stored, which keeps credentials pasted into a setup
  question out of decision data.
- A general refit is promoted unless it regresses against the served head on held-out
  responses; the promoted head is then fitted on the whole history.
- `maistro-server` serves `/v1/decisions` on PostgreSQL deployments and refits hourly.
  Conditional writes keep concurrent replicas consistent.

### Follow-up work

- A local decision model behind `OptionScorer`. Until one is connected, setup cards are
  chosen by keyword search and the thresholds are provisional.
- Provider connection through a setup card (section 8), which depends on #3332 and #3333.
- Recording widget and response families from the persistent agent, and giving the agent
  a preference summary for open-ended responses (section 6).
- Workshop UI for setup cards and preferences.
- Moving the existing routing heads onto per-family heads.

## Consequences

### Positive

- The agent adapts to how each user works across widgets, responses and setup, using one
  mechanism.
- A new installation can offer guided setup on CPU without an external provider.
- Full-history training makes the learned preferences stable under a single correction.

### Negative / Trade-offs

- Recording every decision and response grows storage and requires a retention decision
  for these tables, which are currently marked undecided.
- Existing `DecisionFamily` values and stored heads need migration.
- Silence carries some self-reinforcement even at reduced weight.
- Shipping a local decision model adds download size, memory use and a licensing check
  for the chosen weights.

### Neutral

- Cache-sticky coordinator routing in SPEC-121626-c4b4 is unchanged.
- Learned preferences remain subject to the same inspection and reset expectations as
  SPEC-121626-d7f3.
- This record does not choose a specific model checkpoint.
