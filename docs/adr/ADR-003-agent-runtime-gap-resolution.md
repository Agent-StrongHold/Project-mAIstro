---
id: ADR-003
title: Agent runtime gap analysis (archived branch resolution)
repo: maistro-engine
kind: adr
status: Superseded
created: 2026-04-26
substrate:
  - maistro-engine#ADR-095
implements: []
related: []  # roadmap doc: the gap→tranche ADR ranges in the body are planning
             # numbers, not semantic edges. The original numbering predates the
             # canvas/substrate 041-046 renumber (now ADR-062..067), so pinning them
             # as machine-readable edges would mis-link this to unrelated canvas ADRs.
supersedes: []
superseded-by:
  - maistro-engine#ADR-092326-7ed7
  - maistro-engine#ADR-091
  - maistro-engine#ADR-082126-f69c
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Agents
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-04-26
  - status: Accepted
    date: 2026-04-26
  - status: Superseded
    date: 2026-12-20
---

# ADR-003: Agent runtime gap analysis (archived branch resolution)

**Date:** 2026-04-26  
**Tranche:** T0  
**Depends on:** ADR-095

---

## Supersession (2026-12-20)

The maintainer has retired this historical porting roadmap as an active architectural authority. The Workspace Agent is the successor to the Taskmaster concept; execution remains on the canonical graph/run spine. The following accepted decisions replace the historical roadmap:

| Historical primitive | Current architectural authority |
|---|---|
| Soul | [ADR-092326-7ed7](ADR-092326-7ed7-workspace-agent-identity.md): stable Workspace Agent identity |
| Memory | [ADR-091](ADR-091-memory-model-layers.md): persistent memory and context separation |
| Context | ADR-091, including context assembly |
| Heartbeat | [ADR-082126-f69c](ADR-082126-f69c-recurrence-produces-runs.md): scheduled activation through canonical Runs; persistent goal reconciliation remains a Workspace Agent responsibility |
| Taskmaster | Workspace Agent under ADR-092326-7ed7, with canonical graph execution and governed skill discovery; detailed planning and skill integration remain subject to their own specifications |

This is a lifecycle correction, not a claim that all capabilities are implemented. The Workspace Agent server migration, persistent goal reconciliation and runtime skill discovery remain subject to their current implementation and verification obligations. The historical branch deletion is administrative housekeeping, not runtime acceptance evidence; its completion has not been verified. The original text below is retained for provenance and no longer governs implementation.

## Context

An orphaned branch `origin/claude/compare-bot-frameworks-tFPdY` contained a single commit (`76954c1`, 2026-03-17) adding a gap analysis document comparing maistro-engine against a **full personal-agent runtime** (five primitives: identity, memory, workspace context, scheduled autonomy, skill composability). It was never merged and had no PR open.

The analysis identified five gaps in maistro-engine relative to that reference runtime:

| # | Primitive | Status at time of analysis |
|---|---|---|
| 1 | **Soul** (identity/personality) | MISSING — static system prompt only |
| 2 | **Memory** | Schema defined (`MemoryEntry`, `KnowledgeNode`), not wired |
| 3 | **Context** (workspace awareness) | MINIMAL — description + constraints only |
| 4 | **Heartbeat** (proactive autonomy) | EMPTY MODULE — `scheduler/` had no code |
| 5 | **Taskmaster** (skill composability) | HARDCODED — no runtime skill discovery |

## Decision

1. Keep a **neutral** summary of the agent-runtime gaps in this ADR. The original vendor-specific comparison text was removed per repository naming policy.
2. Delete the orphaned branch once this ADR is committed to `integration`. Its only unique content is captured here and in the gap-analysis stub.
3. Treat the five gaps as the north-star for the porting backlog: each gap is closed by a specific tranche.

**Gap-to-tranche mapping:**
- Gap 1 (Soul) → T8 (`ADR-055` through `ADR-058`)
- Gap 2 (Memory) → T2 (`ADR-011` through `ADR-018`)
- Gap 3 (Context) → T7 (`ADR-049` through `ADR-054`)
- Gap 4 (Heartbeat) → T6 (`ADR-043` through `ADR-048`)
- Gap 5 (Taskmaster/skills) → T5 (`ADR-036` through `ADR-042`)

## Acceptance criteria

- [x] Gap analysis captured in this ADR and the downstream ADR corpus (historical
  `docs/analysis/agent-runtime-gap-analysis.md` removed; provenance in git history)
- [ ] Orphaned branch `origin/claude/compare-bot-frameworks-tFPdY` deleted after this commit merges (manual step — requires `git push origin --delete claude/compare-bot-frameworks-tFPdY`)

## Out of scope

The original document's Phase 3 channel integration recommendations (Slack/Discord). iMessage from approved sources only is the chosen channel; defer to T15+.

## Source references

- Historical branch `origin/claude/compare-bot-frameworks-tFPdY` (orphaned; delete after merge).
