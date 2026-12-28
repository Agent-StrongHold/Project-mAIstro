# Epic #3193 — DAG → Graph: the product's name for its own core

**GitHub:** https://github.com/Agent-StrongHold/Project-mAIstro/issues/3193
**Status:** proposed, not started. Tracked here so the rename is done as a
reviewed change with a glossary, never as a `sed`.
**Companion evidence:** `docs/architecture/CORE-VS-SERVER-PLACEMENT.md` §4–§7
(the DAG product stack is the single most consequential mis-placement),
`docs/architecture/BACKEND-CONSOLIDATION.md` §2.2 (the `/v1/dags` and
`/v1/dag-runs` route families), owner decision 2026-12-20 ("we just renamed
DAGs to graphs because people don't know what DAGs are; graph execution is the
most important part of mAIstro").

## 0. Why this is an epic and not a find-and-replace

The domain the product is built around already exists in core and is already
correct: `maistro.graph.definitions` (`Graph`, `Node`, `Edge`, the versioned
`GraphTemplate` with its candidate → promoting → active lifecycle), the one
mutation boundary (`maistro.graph.editing` — direct / evolve / hill-climb,
`authorized_binding_ids`, `MissingEvidence`, independent-evidence fences
against self-approval), the graph-as-callable registry
(`maistro.graph.dag_registry`: a saved graph is addressable as `dag:<id>` so
the rest of the fleet routes to it like any other agent — which is exactly
"a graph is an agent"), the optimizer, the validator, and the canonical run
spine. Nothing in this epic changes what any of that *does*.

What is wrong is the **word**. "DAG" is the name the code was born with; it
is not the product's name for its most important object, and the owner has
ruled that it should be "Graph." The vocabulary is user-visible in three
places — the `/v1/dags` and `/v1/dag-runs` URL families, the frontend pages
(`DagBuilder.tsx`, `DagRuns.tsx`), and the OpenAPI-generated client types —
and in roughly **340 identifiers across 52 core files and 57 test files**.

A blind rename would corrupt meaning, because "DAG" in this codebase is
**two different words**:

| Sense | Where | Rename? |
|---|---|---|
| **The product object** — a directed graph of nodes that is executed, versioned, optimized | `graph/dag_registry.py`, `graph/dag_validator.py`, `DagDefinition`, `dag_id`, `dag_run_id`, `DagAgentDescriptor`, `DagRegistry`, `DagSynthesizer`, `DagBuilder`, `DagRun`, `/v1/dags`, `/v1/dag-runs`, `DagBuilder.tsx`, `DagRuns.tsx` | **yes → Graph / GraphRun / `graph_id` / `graph_run_id` / `/v1/graphs` / `/v1/graph-runs`** |
| **The adversarial shape** — a prompt-injection pattern the Warden detects | `security/dag_shape/` (`DagShapeVerdict`, `DagShapeStatus`, `dag_shape`, `dag_shape_proportionality`) | **no.** This is "DAG" in the attack-taxonomy sense. Renaming it to "graph shape" would make the Warden's verdict sound like it is about the product object. |
| **A role enum value** — `AgentRole.DAG` | `graph/types.py` | **decide.** If the role means "acts as a graph," it renames; if it means something else, it does not. Must be read, not guessed. |

So the epic's rule is: **one glossary, authored first; every rename cites a
glossary row; anything not in the glossary is not renamed.**

## 1. Scope

### In

1. **Glossary** (`docs/architecture/GRAPH-VOCABULARY.md`): every `dag`/`DAG`
   identifier in the repo, classified as product-object / adversarial-shape /
   undecided, with the target name for the first category and a reason for
   the second. The undecided rows are questions for the owner, listed in §5.
2. **Core rename**, product-object category only, with a deprecation shim so
   in-tree callers and the hive wrappers keep working during the cutover:
   `dag_registry → graph_registry`, `dag_validator → graph_validator`,
   `DagAgentDescriptor → GraphAgentDescriptor`, `DagRegistry → GraphRegistry`,
   `DagDefinition → GraphDefinition` (if it is distinct from
   `definitions.Graph`; otherwise delete it as a duplicate — §4 Q1),
   `dag_id → graph_id`, `dag_run_id → graph_run_id`. The `dag:<id>` agent-id
   convention renames to `graph:<id>` **with an alias period** so registered
   agents stay routable.
3. **Tests**: the 57 files follow the identifiers. No assertion changes
   except where a test asserts the literal `dag:` prefix (those get an
   alias-period case).
4. **Server routes**: `/v1/dags` → `/v1/graphs`, `/v1/dag-runs` →
   `/v1/graph-runs`, with the old paths answering `307`/`410` + a
   `Deprecation` header for one release. Only after the
   BUILD-CORE-FIRST route families that wrap the graph domain have landed
   natively in maistro-server (per the consolidation plan) — renaming a
   route you are about to delete is wasted motion.
5. **Frontend**: `DagBuilder.tsx → GraphBuilder.tsx`,
   `DagRuns.tsx → GraphRuns.tsx`, route slugs, the API paths in `lib/*.ts`,
   and the regenerated `types.gen.ts`. Last, because it depends on (4).
6. **Docs**: this repo's prose that uses "DAG" for the product object.

### Out (deliberately)

- **The Warden's `dag_shape`.** Not renamed. Glossary row records why.
- **The hive-conductor `services/dag_*` modules.** They are being deleted
  (consolidation §4 places them `→ core (extend existing: maistro.graph)` or
  `→ delete`); renaming code on its way out is churn.
- **Alembic migrations and persisted payload keys** that contain `dag_`.
  A migration must keep creating what it created the day it ran; a JSON
  payload key is a storage contract. Renames there need a data migration,
  which is its own issue, not part of the vocabulary change. Listed as §5 Q3.
- **The `AgentRole.DAG` enum value** until Q2 is answered.

## 2. Order of lanes

Each lane is independently green. Nothing here is blocked by the
consolidation except (4) and (5), which are *sequenced after* it.

| Lane | Depends on | Verifies by |
|---|---|---|
| L0 glossary | — | every identifier classified; review signs off the adversarial-shape rows |
| L1 core identifiers + shim | L0 | full maistro-core suite green; `grep` for the old names returns only the shim and the adversarial-shape files |
| L2 tests follow | L1 | same suite, no `dag:`-literal assertion left unaliased |
| L3 `dag:<id>` → `graph:<id>` with alias | L1 | a graph registered under the old id still routes; new registrations use the new id |
| L4 server routes | consolidation's graph routes landed natively | old paths redirect, new paths serve, OpenAPI shows both with deprecation marked |
| L5 frontend | L4 | `types.gen.ts` regenerated from maistro-server; pages renamed; e2e green |
| L6 docs | L1 | prose grep for product-object "DAG" returns nothing |

## 3. What "done" means

- `docs/architecture/GRAPH-VOCABULARY.md` exists and every rename in the
  diff cites a row from it.
- `rg -n '\bdag\b|\bDag[A-Z]|\bDAG\b' packages/maistro-core/src` returns only:
  `security/dag_shape/**`, the `AgentRole` enum value (or its renamed form if
  Q2 says so), and the deprecation shim.
- `/v1/dags/*` answers with a redirect + `Deprecation` header; `/v1/graphs/*`
  serves the same contract.
- No persisted payload or migration is altered by this epic (§5 Q3 tracks
  that separately).

## 4. Risks

- **The `dag:<id>` routing convention is referenced by persisted data** —
  registered agents and delegation grants may name `dag:<id>` as a target.
  L3's alias period is mandatory, not optional; the alias removal is its own
  later issue with a data check.
- **The adversarial-shape sense is easy to over-rename.** A reviewer
  grepping for `dag` will find `dag_shape` and "fix" it. The glossary's
  second table exists so that review has a citable reason not to.
- **Two `Graph`-named things.** `maistro.graph.definitions.Graph` (the
  canonical model) and whatever `DagDefinition` is may not be the same shape.
  If they are, `DagDefinition` is a duplicate that should be deleted, not
  renamed (Q1).

## 5. Open questions for the owner

1. **`DagDefinition` vs `definitions.Graph`** — are they the same object? If
   so, which survives? (Suspected duplicate; needs a read.)
2. **`AgentRole.DAG`** — what does the role mean? If "acts as a graph," it
   renames to `GRAPH`; if it is a topological role in the Warden's sense, it
   stays.
3. **Persisted `dag_` keys** — do any alembic migrations or JSONB payload
   contracts embed `dag_id` / `dag_run_id` as *storage* keys (not just
   Python names)? If yes, that is a data-migration issue to open separately;
   this epic does not touch storage.
4. **The `dag_shape` naming** — confirm it stays. The owner's "people don't
   know what DAGs are" cuts the other way here: the Warden's verdict name
   may *also* want a plainer word ("branching injection"?), but that is a
   security-vocabulary decision, not this epic's.

## 6. Why B came first

The Proposal record (`maistro.graph.proposals`, built before this epic per
owner direction) is the one genuinely new durable thing the graph domain
lacked — the persistent agent's optimization history as data. Building it on
the *current* names means it is a small, reviewable addition. Renaming first
would have meant either naming the new module with a word the owner has
retired or doing the rename and the new model in one unreviewable diff.
