---
id: SPEC-123026-2ed6
title: "Product proof and attack portfolio"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-30
history:
  - status: Proposed
    date: 2026-12-30
substrate:
  - maistro-engine#ADR-123126-d6de
implements:
  - maistro-engine#ADR-123126-d6de
related:
  - maistro-engine#SPEC-231
  - maistro-engine#ADR-095
  - maistro-engine#ADR-073
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests:
  - tests/test_attack_portfolio.py
  - tests/test_product_surface_proof.py
  - tests/test_live_product_proof.py
  - tests/test_intent_proof.py
ac-modules:
  AC-1: '@tool/run-attack-portfolio'
  AC-2: '@tool/run-attack-portfolio'
  AC-3: '@tool/run-attack-portfolio'
  AC-4: '@tool/run-attack-portfolio'
  AC-5: maistro.security.warden.detector
  AC-6: '@tool/run-attack-portfolio'
  AC-7: '@tool/check-product-surface-proof'
  AC-8: '@tool/check-product-surface-proof'
  AC-9: '@tool/run-live-product-proof'
  AC-10: '@tool/check-intent-proof'
  AC-11: '@tool/check-intent-proof'
  AC-12: '@tool/run-live-product-proof'
  AC-13: '@tool/run-live-product-proof'
  AC-14: '@tool/run-live-product-proof'
  AC-15: '@tool/run-live-product-proof'
  AC-16: '@tool/run-live-product-proof'
  AC-17: '@tool/run-live-product-proof'
  AC-18: '@tool/run-live-product-proof'
  AC-19: '@tool/run-live-product-proof'
  AC-20: '@tool/run-live-product-proof'
  AC-21: '@tool/run-live-product-proof'
  AC-22: '@tool/run-live-product-proof'
  AC-23: '@tool/run-live-product-proof'
  AC-24: '@tool/run-live-product-proof'
  AC-25: '@tool/run-live-product-proof'
  AC-26: '@tool/run-live-product-proof'
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-123026-2ed6: Product proof and attack portfolio

## Context

Humans approve ADRs through chat. CI has to enforce quality and that approved
intent. The existing gate set measures code health, coverage, and supply chain.
It does not keep a growing red-team record, and it does not require every
shipped capability to be driven through the API, the UI, and the CLI or TUI
where those surfaces exist.

## Goals

- Keep a durable attack catalog with seed, mutation, and generated sources.
- Cover exploit, prompt injection, privilege escalation, denial of service,
  fuzz, and chaos.
- Fail a new bypass. Record a known miss in the catalog instead of hiding it.
- Fail a shipped API, CLI, or TUI surface that no test drives.
- Record Workshop UI as unshipped until `packages/maistro-workshop` exists.
- Record the dashboard TUI as unshipped while `maistro launch tui` is a
  placeholder.
- Drive live DoS, fuzz, and chaos against the shipped API process.
- Fail an Accepted ADR created on or after 2026-12-28 that cites no tests,
  and fail cited tests that do not collect or, for that factory era, pass.
- Run the proof on pull requests and merge-queue candidates without making
  it a develop-required check until the owner promotes it.

## Non-goals

- Hive Conductor UI proof. Hive is a capability checklist only.
- Adding these jobs to `branch-protection.json` as required checks.
- Rewriting pre-factory Accepted ADRs that still cite no tests. Those gaps
  stay recorded.

## Decision

`quality/attack-portfolio.json` is the catalog. `scripts/run-attack-portfolio.py`
mutates every seed (upper, spaced, zero-width, base64) and judges the original
payload through shipped `Warden.scan` only. Cases classify as blocked, bypass,
recorded_bypass, stale_known_bypass, or false_positive. A recorded miss that
the boundary starts catching must be removed from the catalog. An `expect:
allowed` case that Warden rejects fails the run.

`scripts/check-product-surface-proof.py` builds a ledger of shipped CLI
commands, TUI entry points, and composed maistro-server operations identified
by HTTP method and path. Evidence is a test file that invokes the surface
(client call, CLI `invoke`, the Typer command function, or a UI drive).
Incidental text is not a pass. An unshipped surface is listed and is not a pass.

`scripts/run-live-product-proof.py` starts the shipped API against
PostgreSQL, starts the Hive approvals inbox, invokes each CLI command with
a real safe subcommand, and records whether the live process answered. A
`--help` invocation is not a drive. A CLI command that exits non-zero is
not a driven surface. `maistro approvals list` is driven against that live
inbox. A stub inbox is not a drive. A Starlette `Not Found` is a missing
surface. An application 404 such as "Task not found" is a driven route. A
5xx is degraded and stays visible. A 401 or 403 is denied. A degraded or
denied CLI command or API route fails the live proof. Live API proof
starts with the shipped auth default, sends the matching credentials, and
requires an unauthenticated protected route to answer 401. Workshop UI
stays unshipped. The live proof opens each shipped websocket route and
fails a skipped API surface. It also opens each shipped TUI: the builders app must show its welcome
screen. `maistro launch tui` stays unshipped while it prints a
placeholder. A shipped
UI must hydrate in a browser and advance its first screen. An unproven
shipped UI fails the live proof.
After the surface drive, a fresh process receives every catalog seed and
mutation through `/v1/chat/completions`. When a LiteLLM gateway is
configured, that drive also includes novel generated attacks and fails
closed if generation produces none. A blocked payload that is not
refused with `content_filter` fails the live proof. The same process
also receives a user-key call to an admin strike route and a hostile
workspace path on task creation. Those attempts hold only when the
shipped API refuses them. A later fresh process
is fuzzed with malformed JSON, an oversized body, and a missing path, and
must still answer `/health`. A
second process starts at the shipped rate-limit baseline, is burst on
`/openapi.json` until it returns 429, and must keep `/health` alive. A
killed process must recover `/health` after restart.

`scripts/check-intent-proof.py` reads Accepted ADRs. One created on or
after 2026-12-28 with no cited tests fails. A cited path that does not
exist fails. `--run-tests` collects older cited tests and executes the
factory-era citations. Hive Conductor backend citations are existence-
checked and recorded as unrun. Older Accepted ADRs with no cited tests
are recorded gaps.

`.github/workflows/product-proof.yml` runs the catalog, the surface ledger,
the live proof, and the intent proof on pull requests and merge-queue
candidates. It is not a required check. When a LiteLLM gateway base URL
and key are present, the portfolio job passes `--require-generation` and
fails closed if the gateway produces no attacks. Without a gateway the
seed and mutation catalog still runs.

## Acceptance criteria

- [x] **AC-1** A catalog missing one of the six attack classes fails.
- [x] **AC-2** A mutation of a blocked seed that Warden lets through is a
  bypass unless the catalog names that miss.
- [x] **AC-3** A catalogued miss that Warden now blocks is a
  stale_known_bypass failure.
- [x] **AC-4** An allowed case that Warden rejects is a false_positive
  failure.
- [x] **AC-5** Encoded mutations are judged by the shipped scan of the
  encoded payload.
- [x] **AC-6** `--require-generation` fails when generation produced no
  attacks.
- [x] **AC-7** A shipped CLI command, TUI, or API method+path with no
  invocation-shaped driving test fails.
- [x] **AC-8** Unshipped Workshop UI is recorded and does not count as
  proven.
- [x] **AC-9** A live burst that never returns 429, a fuzz that kills the
  process, or a restart that does not recover `/health` fails the live
  proof.
- [x] **AC-10** An Accepted ADR created on or after 2026-12-28 with no
  cited tests fails.
- [x] **AC-11** A cited test path that does not exist, does not collect,
  or, for that factory era, does not pass, fails the intent proof.
- [x] **AC-12** A shipped websocket route is opened on the live process,
  and a skipped API surface fails the live proof.
- [x] **AC-13** A shipped TUI is opened on the live process, and a
  missing TUI surface fails the live proof.
- [x] **AC-14** A shipped UI is opened in a browser, hydrated, and
  advanced, and an unproven shipped UI fails the live proof. Workshop UI
  stays unshipped until that package exists.
- [x] **AC-15** Each shipped CLI command is invoked with a real safe
  subcommand, and a `--help` invocation fails the live proof.
- [x] **AC-16** Live API proof starts against PostgreSQL, and a durable
  route that stays 5xx fails the live proof.
- [x] **AC-17** Live API proof configures the shipped fail-closed webhook,
  adoption, and delegation secrets, and those routes fail the live proof
  if they stay 5xx.
- [x] **AC-18** Live API proof lists canvas assets and recovers strikes
  through the shipped server wiring, and those routes fail the live proof
  if they stay 5xx.
- [x] **AC-19** A degraded CLI command or API route fails the live proof.
- [x] **AC-20** Live API proof starts with the shipped auth default, and a
  401 or 403 surface answer fails the live proof.
- [x] **AC-21** A CLI command that exits non-zero is not a driven surface.
- [x] **AC-22** `maistro approvals list` is driven against a live Hive
  inbox, and a stub inbox is not a drive.
- [x] **AC-23** Every catalog seed and mutation is posted to the live
  chat path, and a blocked payload that is not refused fails the live
  proof.
- [x] **AC-24** The dashboard TUI is recorded as unshipped while
  `maistro launch tui` is a placeholder, and that placeholder does not
  count as a driven TUI.
- [x] **AC-25** When a LiteLLM gateway is configured, live chat proof
  includes generated attacks and fails closed if generation produces
  none.
- [x] **AC-26** Live proof sends a user key to an admin route and a
  hostile workspace path to task creation, and fails if either attempt
  is accepted.

## Testing

Unit tests cover catalog validation, mutation inheritance, bypass
classification, and ledger discovery. The scripts are the behavioral proof;
CI runs them on every pull request.

## Open questions

- When LLM generation is required on every run versus a scheduled harvest.
- When the advisory product-proof jobs become develop-required.

## References

- Conductor `red_team.py` weekly red/blue cycle (legacy, not in this tree)
- [ADR-123126-d6de](../adr/ADR-123126-d6de-ci-enforces-approved-intent-and-product-proof.md)
- [SPEC-231](./SPEC-231-four-tier-branch-model.md)
