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
substrate: []
implements: []
related:
  - maistro-engine#SPEC-231
  - maistro-engine#ADR-095
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests:
  - tests/test_attack_portfolio.py
  - tests/test_product_surface_proof.py
  - tests/test_live_product_proof.py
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
- Run the proof on pull requests and merge-queue candidates without making
  it a develop-required check until the recorded misses close.

## Non-goals

- Live DoS, fuzz, or chaos against a running stack.
- Hive Conductor UI proof. Hive is a capability checklist only.
- Adding these jobs to `branch-protection.json` as required checks.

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
(client call, CLI `invoke`, or the Typer command function). Incidental text is
not a pass. An unshipped surface is listed and is not a pass.

`scripts/run-live-product-proof.py` starts the shipped API, invokes each CLI
command, and records whether the live process answered. A Starlette
`Not Found` is a missing surface. An application 404 such as "Task not
found" is a driven route. A 5xx is degraded and stays visible. Workshop UI
stays unshipped. The websocket stream is recorded as skipped in this slice.

`.github/workflows/product-proof.yml` runs the catalog, the surface ledger,
and the live proof on pull requests and merge-queue candidates. It is not a
required check. When a LiteLLM gateway base URL and key are present, the
portfolio job passes `--require-generation` and fails closed if the gateway
produces no attacks. Without a gateway the seed and mutation catalog still
runs.

## Acceptance criteria

- A catalog missing one of the six attack classes fails.
- A mutation of a blocked seed that Warden lets through is a bypass unless
  the catalog names that miss.
- A catalogued miss that Warden now blocks is a stale_known_bypass failure.
- An allowed case that Warden rejects is a false_positive failure.
- Encoded mutations are judged by the shipped scan of the encoded payload.
- `--require-generation` fails when generation produced no attacks.
- A shipped CLI command, TUI, or API method+path with no invocation-shaped
  driving test fails.
- Unshipped Workshop UI is recorded and does not count as proven.

## Testing

Unit tests cover catalog validation, mutation inheritance, bypass
classification, and ledger discovery. The scripts are the behavioral proof;
CI runs them on every pull request.

## Open questions

- Which shipped control, other than Warden, owns path-traversal prompts and
  tool-failure invention.
- When LLM generation is required on every run versus a scheduled harvest.

## References

- Conductor `red_team.py` weekly red/blue cycle (legacy, not in this tree)
- [SPEC-231](./SPEC-231-four-tier-branch-model.md)
