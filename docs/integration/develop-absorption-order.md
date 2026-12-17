# Develop absorption order (2026-12-16)

Canonical integration branch: `integration/absorb-develop-tonight` (from `origin/develop`).

## Merge sequence

1. **Develop shell + retirements** — Chrome-tab Workshop shell (#2918), retired legacy surfaces (#2274), Workspace Agent principal (#2900). Conflicts resolve **in favor of `develop`** for AppShell, Home, and routing tables.
2. **Fleet / Builders / Workshop modules** — `feat/fleet-factory-builders-integration` (+ library port): harness, persona packs, SSE/workshop events, Builders egress, canvas/library round-trip. Conflicts resolve **in favor of fleet** for new modules and backend seams unless develop explicitly superseded them.
3. **WIP performance spine** — Cherry-pick or merge `agent/wip-workspaces-home-goal-commit` commits for multipod conductor persistence, SSE fanout, Tier 1–2 chat performance (after step 2 is green).
4. **Decision engine** — **Last.** No merge dependency on classifier/decision-model routing. Persistent Workspace Agent owns orchestration; model/context policy for per-turn selection ships when the decision-engine team lands on top of this branch (hooks: `ClassifierEngine` + `llm_router` / governed `model_chat`, not Conduit roster routing).

## Explicitly out of scope for this absorption

- Replacing Workspace Agent dispatch with Conduit `IntentRegistry` routing.
- Wiring setup “conductor model” into a new decision engine (copy may describe intent; behavior stays gateway default + agent row model until step 4).
- PM Fleet / decision-tree product paths unless already behind feature flags.

## Conflict policy (summary)

| Area | Winner |
|------|--------|
| App shell, top tabs, calm Home | `develop` |
| Workshop backend routes, events, Builders | Fleet integration |
| Chat prompt authority + workspace context | Fleet (`_workspace_messages`) + develop async audit |
| Retired pages (Docs, KnowledgeBase in UI) | `develop` (deleted) |
| Quality ledgers | Fleet rows; re-run `capture-baseline-provenance` before merge to `develop` if gates fail |