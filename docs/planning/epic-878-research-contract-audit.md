# M8 research-contract compliance audit (slice `m8-research-contract-compliance-audit`)

Audit of every research note in `docs/research/` against the 8-point research contract
defined in [`docs/research/README.md`](../research/README.md) ("Research contract", items 1–8).

- Slice: `m8-research-contract-compliance-audit` — decomposition slice of epic
  [#878](https://github.com/Agent-StrongHold/Project-mAIstro/issues/878) (Refs #878).
- Audited at head `a2d6ae9cb11ac42732b809d9faa7c58a61f70ec9` (2026-12-20).
- Scope per the slice plan: enumerate every note listed in the README index **and** every
  note file on disk; score each against the 8 contract elements; record gaps as findings;
  verify README index completeness. **This slice does not fix per-note contract gaps**
  (that is per-family closeout work in slices 2–5); it produces this audit artifact and
  completes the README index so the completeness check passes. No production code is
  changed and no research note file is created or edited.

## Method and scoring rubric

Each note file (`docs/research/*.md`, top level, excluding `README.md`) was scored per
element: **P** = present (a dedicated section or explicit, substantive treatment — named
seams, measured numbers, or an explicit cost/trust statement), **PA** = partial (addressed
only in passing, embedded in another section, or defined only as a future-procedure
requirement), **A** = absent (no treatment found). Evidence cites the note file and line
at the audited head. Line numbers were verified against the files at this head.

For **epic-level family notes** (880, 900, 903, 904, 905, 906–912), an element counts as
**P** when the note operationalizes it for every leaf (per-leaf baselines, cost accounting,
trust rules), which is the epic contract's own operationalization.

Element legend: 1 hypothesis · 2 real MAIstro seam · 3 comparison baseline ·
4 success/failure metrics · 5 implementation/operational cost estimate ·
6 trust-boundary implications · 7 reproducible artifacts or benchmark procedure ·
8 one terminal disposition ({GRADUATE, INCUBATE, REJECT, WATCH}).

## Index completeness check

Pre-audit state (scripted check: every `docs/research/*.md` note file vs. the README
index table rows):

- 47 note files on disk (M8-numbered 880–935 plus 2121); 37 rows in the README index table.
- **10 orphaned notes** (file exists, no index row): `880-advanced-verification-assurance.md`,
  `884-tla-plus-model-checking-execution-concurrency.md`,
  `885-differential-reference-model-testing.md`, `886-workspace-noninterference.md`,
  `887-postgresql-concurrency-race-harness.md`, `888-replay-checkpoint-equivalence.md`,
  `889-metamorphic-testing.md`, `890-crosshair-symbolic-execution-pure-invariants.md`,
  `903-planning-goal-decomposition-graph-synthesis.md`, `925-planning-strategy-benchmark.md`.
- **0 stale entries** (every index row referenced an existing file).

Resolution in this slice: the 10 rows were added to the README index table with the
disposition stated by each note itself (index rows: 880 "per leaf (assurance matrix)";
884/885/887/888/889/890/925 INCUBATE; 886 WATCH; 903 "WATCH (per leaf)"), and the summary
paragraph plus the M8-A prose were updated to match. The check now passes: 47 files /
47 rows / 0 orphans / 0 stale. Out of the check's scope (not M8-numbered):
`docs/research/777-design-studio-salvage/` and the `docs/research/models/` artifact
directory.

## Compliance matrix (a row per note, a column per contract element)

| Note | 1 hyp | 2 seam | 3 baseline | 4 metrics | 5 cost | 6 trust | 7 artifacts | 8 disposition |
|---|---|---|---|---|---|---|---|---|
| [880](../research/880-advanced-verification-assurance.md) (epic) | P | P | P | P | P | PA | P | P (per-leaf matrix) |
| [881](../research/881-execution-lifecycle-state-machines.md) | P | P | P | P | P | P | P | P |
| [882](../research/882-invocation-effect-idempotency-stateful-testing.md) | P | P | P | P | P | P | P | P |
| [884](../research/884-tla-plus-model-checking-execution-concurrency.md) | P | P | PA | P | P | A | P | P |
| [885](../research/885-differential-reference-model-testing.md) | P | P | P | P | P | P | P | P |
| [886](../research/886-workspace-noninterference.md) | P | P | PA | P | P | P | P | P |
| [887](../research/887-postgresql-concurrency-race-harness.md) | P | P | P | P | P | PA | P | P |
| [888](../research/888-replay-checkpoint-equivalence.md) | P | P | P | P | P | P | P | P |
| [889](../research/889-metamorphic-testing.md) | P | P | PA | P | P | A | P | P |
| [890](../research/890-crosshair-symbolic-execution-pure-invariants.md) | P | P | P | P | P | P | P | P |
| [891](../research/891-z3-smt-fire-decision.md) | P | P | P | P | P | A | P | P |
| [893](../research/893-stateful-api-workflows.md) | P | P | P | P | P | P | P | P |
| [894](../research/894-critical-zone-mutation-strategy.md) | P | P | PA | P | P | P | P | P |
| [896](../research/896-coverage-guided-fuzzing-parser-surfaces.md) | P | P | P | P | P | P | P | P |
| [897](../research/897-lean-leanstral-rust-aeneas-correctness-kernel.md) | P | P | PA | P | P | P | P | P |
| [900](../research/900-adaptive-model-routing-escalation-economics.md) (epic) | P | P | P | P | P | P | P | P |
| [903](../research/903-planning-goal-decomposition-graph-synthesis.md) (epic) | P | P | P | P | P | P | P | P (stale rows — finding F10) |
| [904](../research/904-uncertainty-calibration-abstention.md) (epic) | P | P | P | P | P | P | P | P |
| [905](../research/905-inference-systems-open-model-fleets-caching-batching-specialization.md) (epic) | P | P | P | P | P | P | P | P |
| [906](../research/906-information-flow-provenance-agent-security.md) (epic) | P | P | P | P | P | P | P | P |
| [907](../research/907-autonomous-swe-orchestration-multi-agent-repo-execution.md) (epic) | P | P | P | P | P | P | P | P |
| [908](../research/908-persistent-agent-self-models-and-learned-capability-awareness.md) (epic) | P | P | P | P | PA | P | P | P |
| [909](../research/909-human-agent-interaction-generative-ui-mixed-initiative.md) (epic) | P | P | P | P | P | P | P | P |
| [910](../research/910-autonomous-knowledge-acquisition.md) (epic) | P | P | P | P | P | P | P | P |
| [911](../research/911-optimization-search-synthesis-learned-improvement.md) (epic) | P | P | P | P | P | P | P | P |
| [912](../research/912-multi-agent-organization-delegation-topology.md) (epic) | P | P | P | P | P | P | P | P |
| [914](../research/914-task-conditioned-model-routing.md) | P | P | P | P | P | A | P | P |
| [915](../research/915-cheap-model-first-cascades.md) | P | P | PA | P | P | P | P | P |
| [916](../research/916-contextual-bandit-model-routing.md) | P | P | P | P | P | A | P | P |
| [917](../research/917-speculative-parallel-model-calls.md) | P | P | P | P | P | PA | P | P |
| [918](../research/918-concurrency-model-checking-tla-apalache.md) | P | P | A | P | PA | P | P | P |
| [919](../research/919-prompt-model-co-routing.md) | P | P | PA | P | P | P | P | P |
| [920](../research/920-hybrid-vector-graph-retrieval.md) | P | P | P | P | P | P | P | P |
| [921](../research/921-reranking-query-rewriting.md) | P | P | P | P | P | P | P | P |
| [922](../research/922-adaptive-context-budgeting.md) | P | P | P | P | P | P | P | P |
| [923](../research/923-episodic-consolidation-temporal-forgetting.md) | P | P | P | P | P | P | P | P |
| [924](../research/924-provenance-trust-uncertainty-memory-selection.md) | P | P | P | P | PA | P | P | P |
| [925](../research/925-planning-strategy-benchmark.md) | P | P | P | P | P | PA | P | P |
| [926](../research/926-graph-synthesis-from-goals.md) | P | P | P | P | P | P | P | P |
| [927](../research/927-observation-driven-replanning.md) | P | P | P | P | P | P | P | P |
| [928](../research/928-bounded-plan-search.md) | P | P | P | P | P | P | P | P |
| [929](../research/929-graph-pattern-induction-reuse.md) | P | P | P | P | P | A | P | P |
| [930](../research/930-answer-variation-uncertainty-signals.md) | P | P | P | P | P | P | P | P |
| [931](../research/931-historical-outcome-calibration.md) | P | P | P | P | P | P | P | P |
| [934](../research/934-heterogeneous-fleet-benchmark.md) | P | P | P | P | P | P | P | P |
| [935](../research/935-cross-agent-batching-kv-reuse.md) | P | P | P | P | P | P | P | P |
| [2121](../research/2121-gpu-rental-arbitrage.md) | P | P | P | P | P | P | P | P |

## Evidence citations (note → line anchors at the audited head)

- **880**: hyp L22; seam L58; baseline L28; metrics L84/L133; cost L165–188
  (effort/burden/CI scores); trust PA (no-authority assertions L87/L104, no section);
  artifacts L149 + `formal/`; disposition per-row L184 (precursor INCUBATE).
- **881**: hyp L8; seam L4 (`PgRunStore`) + L162; baseline L115; metrics L61/L149;
  cost L147 (~8 s); trust L126; artifacts L61/L170; disposition L146.
- **882**: hyp L5; seam L11; baseline L19; metrics L50; cost ~5 s (Disposition L134);
  trust L149; artifacts L135 (I31 in `formal/INVARIANTS.md`); disposition L134.
- **884**: hyp L18; seam L22 (`maistro.runs.*` counterparts); baseline PA (tool-vs-tool
  comparison L110 only); metrics L71; cost L130; trust A; artifacts L142 +
  `docs/research/models/884-execution-lease/`; disposition L10.
- **885**: hyp L10; seam L16; baseline L5–6/L66 (ordinary-assertion control group);
  metrics L41; cost ~2 s CI (Disposition L187); trust L173; artifacts L44; disposition L187.
- **886**: hyp L5; seam L13/L15; baseline PA (no comparison baseline; Record L72);
  metrics L210–222; cost L213–215; trust L187–233 (FP classes, authority); artifacts
  L40/L76; disposition L234 (WATCH).
- **887**: hyp L5; seam L25/L124 (canonical run tables); baseline L12; metrics L118/L124;
  cost L198 (~2.3 s CI); trust PA (L207 only); artifacts L38; disposition L184.
- **888**: hyp L5; seam L10; baseline L155; metrics L62; cost L132; trust L168;
  artifacts L142; disposition L179.
- **889**: hyp L5; seam L11; baseline PA (gap statement L138 only); metrics L88 (9/9);
  cost L184 ("cost ~nothing"); trust A; artifacts L62; disposition L182.
- **890**: hyp L5; seam L11; baseline L26; metrics L65/L123; cost L163; trust L261;
  artifacts L210; disposition L233.
- **891**: hyp L13; seam L18; baseline L29; metrics L61/L77; cost L99–101; trust A;
  artifacts L9/L36; disposition L97.
- **893**: hyp L5; seam L14; baseline L28; metrics L93; cost ~8 s/PR (Disposition L275);
  trust L299; artifacts L52/L281 (server test job); disposition L275.
- **894**: hyp L5; seam L12/L15 (`security/trust_boundary.py`); baseline PA (L207
  relationship only); metrics L85/L114; cost L49; trust L15/L37; artifacts L85/L227;
  disposition L241.
- **896**: hyp L5; seam L12 (parser surfaces); baseline L35; metrics L86; cost L144;
  trust L1/L8/L81; artifacts L51 (`tests/research/_fuzzlab.py`); disposition L169.
- **897**: hyp L5; seam L13; baseline PA (L154 technique-cost comparison only);
  metrics L39; cost L154; trust L172; artifacts L39/L185; disposition L184.
- **900** (epic): hyp L13; seam L63; baseline L41/L48 (fixed baselines per leaf);
  metrics L79; cost L54 (per-leaf burden); trust L129; artifacts L79/L92;
  disposition L139 (family INCUBATE).
- **903** (epic): hyp L6; seam L14; baseline L138–156 (operationalized); metrics L59–137;
  cost L53; trust L156; artifacts L138/L197; disposition L165 (per-leaf — rows for
  #925/#928/#929 are stale, finding F10).
- **904** (epic): hyp L6; seam L11; baseline L107/L122; metrics L33; cost L140;
  trust L143; artifacts L115; disposition L157.
- **905** (epic): hyp L8; seam L21/L60; baseline L93/L103/L137/L161; metrics L204/L238;
  cost L176 (measurement contract); trust L43/L161; artifacts L204; disposition L262.
- **906** (epic): hyp L5; seam L15; baseline L151/L222; metrics L56; cost L151/L168;
  trust L56–216 (subject matter); artifacts L56; disposition L217.
- **907** (epic): hyp L9; seam L15; baseline L130; metrics L135; cost L124; trust L152–176;
  artifacts L135; disposition L152.
- **908** (epic): hyp L5; seam L31; baseline L46–47; metrics L120/L170; cost PA
  (leaf-question storage cost L152); trust L16–30/L157; artifacts L157; disposition L179.
- **909** (epic): hyp L5; seam L49; baseline L66/L81/L109; metrics L215; cost L68–69/L109;
  trust L34/L74; artifacts L200; disposition L224.
- **910** (epic): hyp L7; seam L13; baseline L85; metrics L60/L104; cost L83/L89;
  trust L28/L62; artifacts L83; disposition L113 (prose line, no heading).
- **911** (epic): hyp L5; seam L15; baseline L61/L66; metrics L127; cost L111;
  trust L15–46/L137; artifacts L115; disposition L137.
- **912** (epic): hyp L8; seam L14; baseline L81; metrics L87; cost L80/L98; trust L122–130;
  artifacts L87/L102; disposition L102.
- **914**: hyp L5; seam L11/L13 (`CostAwareRouter`); baseline L1/L8 (shipped static
  router); metrics L81; cost L8/L26; trust A; artifacts L160 (reusable evaluator);
  disposition L150.
- **915**: hyp L6; seam L11; baseline PA (L95 procedure only); metrics L47; cost L109;
  trust L112; artifacts L95; disposition L123.
- **916**: hyp L7; seam L12; baseline L31/L44 (`static-router`); metrics L55/L67;
  cost L17/L67; trust A; artifacts L25; disposition L152.
- **917**: hyp L5; seam L11/L14 (`ModelChatEgress`); baseline L18/L28 (serial fallback);
  metrics L55/L57; cost L50/L57; trust PA (governed egress L14/L118, no section);
  artifacts L26/L28; disposition L108.
- **918**: hyp L5; seam L9; baseline A; metrics L20 (41 checks); cost PA (L70 procedure
  step only); trust L73; artifacts L29–34 (checker test file); disposition L77.
- **919**: hyp L6; seam L12; baseline PA (L128 procedure only); metrics L55; cost L82/L140;
  trust L147; artifacts L128; disposition L158.
- **920**: hyp L5; seam L11; baseline L36/L54; metrics L42; cost L39/L80; trust L160;
  artifacts L138; disposition L170.
- **921**: hyp L5; seam L10; baseline L70/L146; metrics L45; cost L152; trust L160;
  artifacts L140; disposition L169.
- **922**: hyp L5; seam L13; baseline L23; metrics L55; cost L76/L217; trust L226;
  artifacts L203; disposition L237.
- **923**: hyp L5; seam L11; baseline L39; metrics L60; cost L94; trust L167;
  artifacts L172; disposition L180.
- **924**: hyp L5; seam L13; baseline L55/L112; metrics L58/L105; cost PA (L98/L137
  experimental costs; no operational accounting); trust L201; artifacts L65/L172;
  disposition L212.
- **925**: hyp L12; seam L18; baseline L30–45 (matched-budget three-arm comparison);
  metrics L60/L111; cost L129–142 (fidelity/cost caveats); trust PA (L9 only);
  artifacts L30 (`tests/research/planning_benchmark/`); disposition L143.
- **926**: hyp L6; seam L12; baseline L184/L223; metrics L50; cost L93/L129; trust L189;
  artifacts L167; disposition L202.
- **927**: hyp L8; seam L13; baseline L22 (no-replan); metrics L42; cost L145; trust L148;
  artifacts L127; disposition L160.
- **928**: hyp L5; seam L11; baseline L34–60 (one-shot width-1 degenerate); metrics L34;
  cost L99; trust L106; artifacts L34–37; disposition L114.
- **929**: hyp L5; seam L11; baseline L49/L97; metrics L97; cost L147 (8.7×); trust A;
  artifacts L51/L97; disposition L145.
- **930**: hyp L7; seam L12; baseline L133; metrics L30; cost L22/L116; trust L145;
  artifacts L123; disposition L158.
- **931**: hyp L10; seam L15; baseline L51; metrics L61; cost L54/L121; trust L124;
  artifacts L105; disposition L133.
- **934**: hyp L6; seam L15; baseline L53/L66/L97; metrics L126; cost L31/L255; trust L276;
  artifacts L66/L255; disposition L289.
- **935**: hyp L5; seam L9; baseline L35 (85.52¢ full-price baseline); metrics L26;
  cost L26–55; trust L28 (direct-egress debt); artifacts L34/L46; disposition L55.
- **2121**: hyp L7; seam L23; baseline L11/L61/L162; metrics L112; cost L207–227;
  trust L227; artifacts L61/L207; disposition L239.

## Findings (gaps recorded; not fixed in this slice)

Absent elements (7):

- **F1** — `docs/research/884-tla-plus-model-checking-execution-concurrency.md`: trust
  boundary implications absent (no trust/fidelity-authority treatment; only fidelity risks
  at L121, which is measurement fidelity, not a trust boundary).
- **F2** — `docs/research/889-metamorphic-testing.md`: trust boundary implications absent
  (no trust/authority content anywhere in the note).
- **F3** — `docs/research/891-z3-smt-fire-decision.md`: trust boundary implications absent
  (cost and method sections exist; no trust treatment).
- **F4** — `docs/research/914-task-conditioned-model-routing.md`: trust boundary
  implications absent (`Threats to validity` L135 is oracle validity, not trust).
- **F5** — `docs/research/916-contextual-bandit-model-routing.md`: trust boundary
  implications absent (safety-of-policy L112 is routing quality, not a trust boundary).
- **F6** — `docs/research/918-concurrency-model-checking-tla-apalache.md`: comparison
  baseline absent (machinery-only WATCH note; no baseline against which the technique's
  value is to be measured).
- **F7** — `docs/research/929-graph-pattern-induction-reuse.md`: trust boundary
  implications absent (L44/L69/L77 are experiment guards, not trust boundaries).

Partial elements (13): 880 trust (L87/L104), 884 baseline (L110), 886 baseline (Record
L72), 889 baseline (L138), 894 baseline (L207), 897 baseline (L154), 887 trust (L207),
908 cost (L152), 915 baseline (L95), 917 trust (L14/L118), 918 cost (L70), 919 baseline
(L128), 924 cost (L98/L137), 925 trust (L9).

Cross-note inconsistencies (recorded for the family closeout slices; not fixed here):

- **F10** — `docs/research/903-planning-goal-decomposition-graph-synthesis.md` L169/L183/L188
  dispositions D1 (#925), D4 (#928), D5 (#929) as **WATCH**, but the leaf notes' own
  terminal dispositions are **INCUBATE** (`925-planning-strategy-benchmark.md` L143,
  `928-bounded-plan-search.md` L114, `929-graph-pattern-induction-reuse.md` L145). The
  README rule is that dispositions are owned by the individual notes; the epic note's
  Dispositions section is stale against three of its five leaves.
- **F11** — the README summary paragraph said "seven are INCUBATE" before this slice; with
  the orphan leaves indexed from their own notes, 14 leaves hold INCUBATE (881, 884, 885,
  887, 888, 889, 890, 894, 896, 914, 916, 925, 928, 929). Updated in this slice.
- **F12** — `docs/research/910-autonomous-knowledge-acquisition.md` states its terminal
  disposition as a prose line ("Disposition: WATCH", L113) without a `## Disposition`
  heading, unlike every other note. Cosmetic; recorded for the M8-K closeout.

Terminal-disposition census at this head (per notes' own dispositions, now mirrored by
the index): 2 GRADUATE (882, 893), 14 INCUBATE (881, 884, 885, 887, 888, 889, 890, 894,
896, 914, 916, 925, 928, 929), 0 REJECT, 19 WATCH (leaf-level), plus epic/family rows
(880 per-leaf, 900 INCUBATE family, 903/904/906/907/912 per-leaf/per-candidate/per-direction
WATCH, 905/908/909/911 WATCH epic).
