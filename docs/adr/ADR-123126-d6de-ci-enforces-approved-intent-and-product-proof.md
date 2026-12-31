---
id: ADR-123126-d6de
title: "CI enforces approved ADR intent and proves shipped product surfaces"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-31
accepted: 2026-12-31
history:
  - status: Proposed
    date: 2026-12-31
  - status: Accepted
    date: 2026-12-31
    reason: owner directed a factory gate that keeps a mutated attack portfolio and proves shipped surfaces through the API, UI, and CLI or TUI
substrate:
  - maistro-engine#ADR-073
  - maistro-engine#ADR-082526-ef55
implements: []
related:
  - maistro-engine#ADR-095
  - maistro-engine#SPEC-123026-2ed6
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests:
  - tests/test_attack_portfolio.py
  - tests/test_product_surface_proof.py
  - tests/test_live_product_proof.py
  - tests/test_intent_proof.py
  - packages/maistro-core/tests/security/warden/test_detector.py
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-123126-d6de: CI enforces approved ADR intent and proves shipped product surfaces

## Context

This repository is a software factory. Humans approve ADRs. After that
approval, CI has to keep quality and the approved intent honest. The existing
gate set measures code health, coverage, and supply chain. It does not keep a
growing red-team record, and it does not require every shipped capability to
be driven through the API, the UI, and the CLI or TUI where those surfaces
exist.

Warden ([ADR-073](ADR-073-warden-sentinel.md)) is the shipped scan that judges
prompt and instruction attacks. A catalog that records a miss is honest only
while that scan still lets the miss through. An Accepted ADR created in the
factory era that cites no tests leaves the approved decision unenforced.

## Decision

1. **Attack portfolio.** Pull requests and merge-queue candidates run a durable
   catalog of exploit, prompt injection, privilege escalation, denial of
   service, fuzz, and chaos attacks. Seeds are mutated. Novel attacks may be
   generated through a configured LiteLLM-compatible gateway. When that
   gateway is configured, generation is required and fails closed if it
   produces no attacks. Every case is judged by shipped `Warden.scan`. A new
   bypass fails. A catalogued miss stays visible until the scan catches it.
2. **Product proof.** A shipped CLI command, TUI, or API method and path with
   no invocation-shaped driving test fails. Workshop UI is recorded as
   unshipped until `packages/maistro-workshop` exists. Hive Conductor is a
   capability checklist, not the product UI.
3. **Live stress.** The shipped API process is fuzzed, burst until the
   baseline rate limit returns 429, and killed and restarted. The process
   must keep answering `/health`. Each shipped websocket route is opened
   on the live process. Each shipped TUI is opened on the live process.
   Each shipped UI is opened in a browser, hydrated, and advanced.
   Each shipped CLI command is invoked with a real safe subcommand.
   Live API proof starts against PostgreSQL, and a durable route that
   stays 5xx fails the live proof. Live API proof also configures the
   shipped fail-closed webhook, adoption, and delegation secrets.
   Canvas asset listing and admin strike recovery fail the live proof
   if they stay 5xx. A degraded CLI command or API route fails the live
   proof. Live API proof starts with the shipped auth default, and a 401
   or 403 surface answer fails the live proof. A CLI command that exits
   non-zero is not a driven surface. `maistro approvals list` is driven
   against a live Hive inbox. A stub inbox is not a drive. Every catalog
   seed and mutation is posted to the live chat path, and a blocked
   payload that is not refused fails the live proof. Live proof also
   sends a user key to an admin route and a hostile workspace path to
   task creation, and fails if either attempt is accepted. The dashboard
   TUI stays unshipped while `maistro launch tui` is a placeholder. When
   a LiteLLM gateway is configured, live chat proof includes generated
   attacks and fails closed if generation produces none.
4. **Intent.** An Accepted ADR created on or after 2026-12-28 must cite tests.
   Those paths must exist. Factory-era citations must pass. Older Accepted
   ADRs with no cited tests stay recorded gaps.
5. **Advisory until promoted.** These jobs run on pull requests and
   merge-queue candidates. They stay off the develop-required set until the
   owner promotes them.

## Consequences

### Positive

- A regression that lets a catalogued attack through, or that ships a surface
  no test drives, fails the advisory proof.
- An Accepted factory-era ADR with no cited tests fails intent proof.

### Negative / Trade-offs

- The jobs are advisory, so a red product-proof run does not by itself eject a
  merge-queue candidate.
- LLM generation stays optional on a runner with no gateway configured.
- Pre-factory Accepted ADRs with no cited tests remain recorded gaps.

### Neutral

- Hive Conductor backend citations are existence-checked and recorded as
  unrun.
