---
inventory-delta:
  packages/maistro-core/tests: +17
---
# 2991-self-facts-dynamics-separation

Added
`packages/maistro-core/tests/memory/learnings/test_m8i_self_facts_dynamics_separation_research.py`
(+17 tests, 0 removed) — the M8-I slice-#2991 research harness
(`self-facts-dynamics-separation`, epic #908, families F and H). Research
artifact, not product code; it drives the shipped engine
(`InMemoryLearningLifecycle` + `InMemoryLearningStore`) with self-fact-shaped
fixtures and no services:

- Decay transfer (family F): linear per-silent-hour decay under the shipped
  institutional parameters (0.5 → 0.40 after 10 h, floor 0.1 at 40 h,
  floor-held re-sweeps, no double-charging), retirement with evidence rather
  than deletion, reinforcement restarting the decay clock, and the concrete
  stale-belief finding that one reinforcement per silent day does not sustain
  a self-fact (0.31 → floor after one further 24 h gap).
- Contradiction transfer: both sides lowered by the shipped weaken delta
  (0.5 → 0.45), one unresolved `ConflictRecord` per pair (re-registration
  appends evidence, not records), both sides retrievable while unresolved,
  self-contradiction refused, review resolution required to say what was
  decided, and a superseded side dropping the pair from the active-pairs read.
- Revisability transfer: supersession keeping the old row with cross-linked
  `SUPERSEDED` evidence, consolidation deriving one row at the strongest
  source standing while retaining the sources.
- Separation pins (family H): one Persona per Workspace still enforced and
  untouched by self-fact runs; cross-user promotion still refused and audited
  (`CrossUserPromotionError` + one `denied` entry) with zero user-model rows
  created; org/agent isolation through the shipped scope rule including the
  blank-org non-wildcard; promoted self-facts surfacing only to their own
  agent via the agent-attributed `get_promoted`/`find_relevant` prompt path;
  self-fact writes failing closed without declared write authority
  (`MemoryUndeclaredModeError`, `MemoryWriteDenied`).
- Ownership evidence: the Python (`matches_learning_scope`) and SQL
  (`learning_scope_predicate`) spellings of the one scope rule agree on the
  self-fact fixture matrix against a real SQLite table — no third
  compilation — and a structural pin that the experiment constructs only the
  shipped engine classes (no subclass, wrapper, or fork).

Companion record: `docs/research/908-self-facts-dynamics-separation.md`.
