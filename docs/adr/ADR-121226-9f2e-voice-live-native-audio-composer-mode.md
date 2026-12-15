---
id: ADR-121226-9f2e
title: "Live native audio is a latching mode of the chat composer; no second execution path, no provider commitment, no silent fallback"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-12
substrate:
  - maistro-engine#ADR-083026-5fab
implements: []
related:
  - maistro-engine#ADR-082826-51b9
supersedes: []
superseded-by: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/hive-conductor/backend/tests/test_voice_live_sessions.py
  - packages/hive-conductor/tests/e2e/voice-live-control.spec.ts
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-12
    reason: >-
      records the decision #2810 (M8-J) implements: how the latching
      hands-free native audio mode binds to the canonical chat authority, what
      the consent sheet must name, and what graduation evidence is still
      outstanding before default availability. Proposed for owner
      ratification, not self-accepted.
---

# ADR-121226-9f2e: Live native audio is a latching mode of the chat composer

Implements #2810 (M8-J) under epic #909. Depends on the durable chat session
(#1822, closed); compares against the text + one-shot dictation composer
(#2809, open). Related: #804, #2556, #900. **No provider commitment is made
here** — the mode is provider-neutral by construction.

## Context

M8-J asked whether a latching hands-free *native* audio mode should graduate
from exploration into the persistent Workspace Agent, and what evidence the
graduation needs. The product already has two voice surfaces that must not be
confused with it: the contained `/v1/voice/intent` route (conversation-only,
M0 containment, #440/#484) and the device satellite credential (#316). The
composer has one-shot dictation planned under #2809 — capture → transcribe →
reviewed text — which is a *different mode*: audio in, text out, no duplex, no
barge-in.

## Decision

1. **The mode is a composer mode, not an agent.** A live session brokers
   nothing but consent, scoped credentials, lifecycle and telemetry. A
   finalized audio transcript enters execution exactly where a typed message
   does — `/v1/chat/stream` → `chat_runs.admit_turn` → one canonical Run
   (#1037) — so audio turns hold the same authorized artifacts as typed
   commands, and the `Goal → Graph → Run → NodeRun → Attempt` model stays the
   only execution authority. Partial transcripts are display-only and never
   execute; turn identity and dedupe reuse the client turn key (ADR-083026-5fab).

2. **Native duplex or nothing.** Only a `native-duplex` provider (audio in,
   audio out, interruption) is registrable. A chained transcription + TTS
   pipeline is a different mode and is deliberately unrepresentable in the
   transport interface — "never a silent fallback" is a type-level fact, and
   an unregistered provider answers 409 and renders an explicit
   "unavailable" plate.

3. **Consent precedes capture, always.** The sheet must name the provider,
   audio destination, retention, transcript policy, metering and the active
   Project before any `getUserMedia` call. The server mints provider-scoped,
   expiring ephemeral credentials only after affirmative consent and
   ownership checks; the deployment's provider key never crosses to the
   browser. An unauthorized Project de-scopes to the session's Workspace
   scope rather than leaking.

4. **The latch is the interaction.** One activation latches listening;
   release does nothing; the second activation ends. Mute stops outgoing
   audio at the track; End releases tracks, playback, transport and the
   provider session including a pending connection. Hidden tab, transport
   loss, credential expiry and the idle timeout all default-stop; restart is
   always deliberate (a re-latch re-asks consent). Nothing persists to
   storage, so a reload always comes back Off.

5. **No provider commitment.** The shipped adapter speaks an
   OpenAI-compatible realtime wire; registering it requires explicit
   deployment settings (provider, base URL, model, resolvable key). No model,
   vendor or endpoint is bundled as a default. The ephemeral credential
   pattern is provider-portable.

## Reconciliation with the issue text

#2810's control plate and session design are adopted as written. Two points
needed explicit decisions, recorded here rather than improvised:

- **"Server issues scoped, expiring session credentials"** is satisfied by
  the provider-issued ephemeral client credential minted server-side after
  policy checks, plus a control-plane token bound to the live session. The
  control plane itself stays behind `AuthMiddleware` (a token-only path would
  be a second authorization path, which this repo does not add).
- **Audio-turn admission, interruption, dedupe and Run linkage are defined
  before actions:** audio turns are ordinary admitted turns (dedupe via
  turn id), barge-in only stops *playback* and cancels the provider reply —
  it never cancels or amends an admitted Run, and the persisted transcript
  remains the session's truth. A spoken stop is never treated as proof a
  remote action was cancelled; no tool execution is reachable from the live
  mode at all in v1 (M0 containment continues to apply on the chat path).

## Graduation evidence status (owner review required)

| AC | Status at this head |
|----|---------------------|
| AC1 (real provider, two hands-free turns, barge-in, mode switches, explicit end) | Implemented and machine-tested with a provider double (`backend/tests/test_voice_live_sessions.py`) and browser-tested control plate (`tests/e2e/voice-live-control.spec.ts`). **Real-provider walkthrough still required** — not demonstrated here. |
| AC2 (instrumentation: time-to-first-audio, interruption latency, placements, duplicates, corrections, provider usage, failures; distributions not averages) | Ledger + `GET /v1/voice/live/report` implemented and tested. **Paired device/browser scenario reports not yet collected.** |
| AC3 (zero outgoing audio after mute/end; hidden/disconnect default stop; permission denial, connection loss, expired credential, rapid toggles, cross-Project leakage; edit and draft preserved) | Server-side guarantees tested (expiry 410, release-on-hidden/disconnected, idempotent end, cross-user/Workspace/Project refusals); client plate tested (mute/end release, no fallback, consent gate, and — 2026-12-14 — headset removal: a capture track that ends on its own is a default stop with an explicit alert, never a live plate over a dead microphone; `frontend/tests/voice-live-transport.test.mjs`). **Real-browser audio-privacy verification still required.** |
| AC4 (decision record vs #2809, privacy and cost limits, rollback, owner-reviewed graduation recommendation) | This ADR. **Owner ratification outstanding; recommendation cannot be self-accepted.** |

**Privacy and cost limits:** no raw audio in ordinary telemetry (only
durations and latencies are recorded, event payloads are bounded, and the
ended-session ledger is capped); provider audio flows browser↔provider over
the ephemeral credential and is not proxied through Conductor; provider
metering is reported per completed task.

**Rollback:** the mode is opt-in per deployment (`voice_live_provider` unset
by default = the mode does not exist). Rolling back is unsetting the
configuration; no data migration exists to undo and no default surface
changes.

**Recommendation to the owner:** graduate the *capability* (this mode ships
disabled-by-default and provider-neutral), defer *default availability*
until AC1–AC3 have owner-run walkthrough evidence against one real registered
provider, per the table above.
