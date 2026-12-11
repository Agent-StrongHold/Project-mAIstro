# EPIC M8-G (#906) decomposition — slice plan

Epic: [#906](https://github.com/Agent-StrongHold/Project-mAIstro/issues/906) —
"Explore information-flow, provenance, and advanced agent security controls"
(milestone M8, priority P3, area: security, parent initiative #879).

This plan was produced at base `47fe63e70241` by reading the epic, the existing
security substrate (ADR-073 Warden+Sentinel, ADR-068 authorization, ADR-091
memory model layers, ADR-057/SPEC-249 exposure modes), and reachable production
code at that head. It decomposes the epic's research candidates into sequenced
slices; it is a planning document only and changes no product code.

## State at the decomposition base (evidence, not assumptions)

Re-verified at `47fe63e70241`:

- **No taint/label propagation exists.** `grep` for "taint", "information.flow",
  "info.flow" across `packages/maistro-core/src/maistro/` returns zero
  security-label or taint-tracking machinery. `external_content.py` wraps
  untrusted text with boundary markers and detects injection patterns, but the
  wrapper is a string envelope — no per-value label follows the data through
  tool results, memory writes, or context assembly.
- **Provenance is execution-scoped, not content-classified.** `Learning` and
  `EpisodicMemory` persist `run_id`, `node_run_id`, `attempt_id`
  (`memory/learnings/store.py:112-114`); `context_assembly.py:117` renders the
  producing Run in Layer 4 assembly. What is absent is a trusted/untrusted
  content classification on stored memories or tool results.
- **Warden is detection, not flow control.** Four-layer detection (regex →
  heuristic → semantic tool-poisoning → optional LLM classifier,
  `warden/detector.py`) at trust boundaries. Verdicts are `flag`/`clean`
  (`_types.WardenVerdict`); they do not attach a flow label that downstream
  sinks can enforce against.
- **Sentinel policy is pre/post-call pipeline.** `sentinel/policy.py` runs
  permissions, argument limits, Warden scan, PII filter, token optimization,
  audit. Each stage emits a verdict; none propagate a taint label from tool
  input through to memory or outbound egress.
- **Delegation authority is host-granted and durable.** `sentinel/delegation.py`
  + `delegation_durable.py` implement ADR-068 host-authorized grants bound to
  execution identity. `dag_shape/evaluator.py` evaluates graph shape against
  tiers. **Capability attenuation during delegation is not implemented**:
  `Agent._delegate` forwards `auth` unchanged (per Codex review finding on
  PR #1959); `evaluate_delegability` is called only by the DAG-shape evaluator,
  not the in-process delegation path.
- **Outbound policy is default-on at the transport seam.**
  `security/outbound.py` + `ssrf.py` enforce ADR-082326-5386 via
  `GuardedTransport`. The transport cannot distinguish operator-configured URLs
  from agent-influenced URLs (documented design limit).
- **PII filter is pattern-based redaction.** `sentinel/pii_filter.py` covers
  secrets, payment cards, SSN, phone numbers; multi-view detection (canonical,
  homoglyph-folded, percent-encoded, Base64). Known scope limits: no NER for
  names/addresses/DOB, no national IDs beyond US SSN.
- **RLPHD predictive approval is glass-box.** `sentinel/rlphd.py` implements
  SPEC-248 per-(principal, action-class) confidence threshold with pure
  sigmoid prediction and dual-signal weight update.
- **No semantic exfiltration detection beyond Warden Layer 2.5.**
  `warden/semantic.py` catches action+object+prescriptive social-engineering
  patterns in tool results. No detection of gradual/indirect exfiltration
  across multiple tool calls or memory accumulations.
- **Graph events carry run/node/role/phase but no security labels.**
  `graph/events.py:GraphEvent` has `type`, `run_id`, `node_id`, `role`,
  `phase`, `timestamp`, `detail` — no taint, classification, or flow-label
  field.
- **Memory exposure modes (ADR-057/SPEC-249) gate write authority** via
  `memory/exposure.py:require_write_authority`, fail-closed on undeclared mode.
  This is the strongest existing seam for any trust-aware memory assembly
  experiment.

Epic-level disposition today: WATCH — the eight candidate families end
individually in GRADUATE / INCUBATE / REJECT / WATCH, and the epic is done
only when every leaf carries a documented disposition.

## Slices (dependency order)

### Slice 1 — `taint-provenance_labels` (P1)

The foundational experiment: does attaching per-value information-flow labels
to tool results and memory entries enable enforceable sink policies that
text-only guardrails cannot express?

Scope:

- define a minimal label lattice (e.g. `trusted | operator_configured |
  agent_generated | external_untrusted | tool_result`) as a research
  instrument only — no production type changes to `GraphEvent`, `Learning`,
  or `EpisodicMemory` until a GRADUATE decision routes through the
  persistent-Agent/memory owners;
- prototype label attachment at the two strongest seams: (a) Sentinel
  post-call (`sentinel/policy.py` `_post_call_pipeline`) where Warden
  verdicts already exist but produce no persistent label; (b) memory store
  writes (`memory/learnings/store.py:112-114`) where execution provenance
  already persists;
- define one sink policy prototype: "an `external_untrusted`-labeled value
  cannot appear in a system-prompt context block without passing through
  `wrap_external_content`" — measured as detectable violations on canonical
  test fixtures;
- evaluate bypass resistance: encoding evasion (Base64, percent-encoding),
  label stripping through string concatenation, label downgrade through
  agent-written memory that re-quotes external content;
- the leaf ends GRADUATE / INCUBATE / REJECT / WATCH with the six comparison
  dimensions from the epic contract (bypass resistance, false positives,
  developer burden, runtime cost, explainability, enforceability).

Acceptance criteria:

- the label lattice and sink policy are reproducible in-process against
  `packages/maistro-core/src` with no services required;
- bypass-resistance tests exercise at least encoding evasion and
  concatenation stripping;
- runtime cost is measured on the Sentinel pre/post-call pipeline with
  labels vs. without, at matched workload;
- no production type or API signature changes land in this slice — the
  prototype is research instrumentation over existing seams.

Depends on: nothing (all substrate seams are landed).

### Slice 2 — `capability_attenuation_delegation` (P1)

The delegation-path gap the Codex review named: no explicit caller-to-child
monotonicity check when work moves to a less-trusted agent. Note the baseline:
the shipped in-process path is *not* unrestricted auth forwarding —
`Agent._delegate` already routes through `_authorize_delegation()`, and
`InMemoryDelegationAuthority.authorize()` intersects requested actions with
the host grant (see `packages/maistro-core/tests/security/test_delegation_authority.py`,
which verifies the child receives only `read_file`). The unchanged-auth
fallback applies only when no delegation authorizer is wired. The prototype
must therefore attribute to itself only enforcement *beyond* that shipped
action-envelope restriction.

Scope:

- prototype capability attenuation as a research wrapper over the shipped
  `DelegationAuthority` (`sentinel/delegation.py`): a delegation request
  carries a requested-Action set and the wrapper verifies the target's
  grant is a subset of the caller's grant, refusing escalation;
- evaluate on the actual delegation paths (not the DAG-shape evaluator's
  `evaluate_delegability`, which is only called by shape evaluation):
  `Agent._delegate` (in-process) and `agent.delegate_remote`
  (`A2ADelegator`'s roster allow-list);
- measure attenuation strictly against the shipped envelope baseline:
  runtime deltas and refusals are compared to the host-grant-intersection
  behavior already present, so existing enforcement is not misattributed
  to the prototype;
- measure: does attenuation catch escalation attempts (target requests
  `write` when caller holds `read` only) without breaking legitimate
  delegation on canonical Graph workloads;
- false-positive rate: legitimate delegation refusals on workloads that
  currently succeed;
- the leaf ends with a documented disposition; any GRADUATE routes to the
  Sentinel/authorization owners (ADR-068), not to a new authority.

Acceptance criteria:

- attenuation prototype is a wrapper, not a fork: the shipped
  `DelegationAuthority` and `DelegationGrant` types are unchanged;
- escalation-refusal is proven by negative tests (caller with `read` cannot
  delegate `write`);
- legitimate-delegation survival is proven by running canonical Graph
  workloads with attenuation enabled;
- no second authorization path is created — attenuation consults the
  existing `DelegationAuthority` only.

Depends on: Slice 1 (label lattice defines what "capability" means in
attenuation context — soft dependency; may proceed in parallel with the
existing Action enum as the capability vocabulary).

### Slice 3 — `indirect_injection_persistence` (P1)

Indirect prompt injection that survives transformations: a hostile payload in
a tool result that persists through memory write → context assembly → next
Run's system prompt, evading Warden at each boundary.

Scope:

- construct a test corpus of injection payloads designed to survive: (a)
  Warden Layer 1 regex (already tested by `test_warden_heuristics.py`),
  (b) NFKC normalization and invisible-char stripping
  (`external_content._normalize_text`), (c) memory write → read round-trip
  (encoding transforms, truncation, Layer 4 context assembly rendering),
  (d) the Sentinel post-call pipeline;
- measure the survival rate at each stage; identify which transformations
  are lossy enough to defeat detection and which preserve the payload;
- prototype one defense: a "persistence check" that re-scans content at
  context-assembly time (Layer 4, `memory/context_assembly.py`) using the
  shipped Warden, comparing against the tool-result-time scan verdict;
- the leaf ends with a disposition; GRADUATE routes to the Warden owners
  (ADR-073) and the memory-assembly owners (ADR-091).

Acceptance criteria:

- the test corpus and survival-rate measurements are reproducible with no
  services required;
- at least three transformation paths are exercised (encoding, truncation,
  round-trip through memory store);
- the persistence-check prototype is measured for false-positive rate on
  benign content that happens to contain instruction-like language;
- negative findings (Warden already catches everything tested) are recorded
  as first-class results.

Depends on: Slice 1 (label lattice makes the "this content was once-scanned
but label was lost" gap explicit).

### Slice 4 — `trust_aware_context_assembly` (P2)

ADR-091 Layer 0–4 context assembly ranks by weight and scope; it does not
consider the trust classification of the content being assembled. This slice
asks: does trust-aware ranking improve security without degrading task
completion?

Scope:

- prototype trust-aware assembly as a research policy alongside the shipped
  `ContextAssemblyPolicy` (`memory/context_assembly.py`): same Layer 0–4
  structure, but Layer 4 (agent task context from prior Runs) applies a
  trust-tier penalty to weight when the producing Run's tool results were
  flagged by Warden;
- baseline: the shipped policy's weight-only ranking (ADR-091 weight bands);
- measure: (a) does the trust-aware policy reduce the rate of flagged
  content appearing in assembled context, (b) at what cost to task
  completion rate on canonical benchmarks, (c) does the penalty interact
  with the ALWAYS_INCLUDE exemption for REGRET memories;
- the leaf ends with a disposition; GRADUATE routes to the memory-assembly
  owners (ADR-091) as a proposed policy variant, not a second assembly path.

Acceptance criteria:

- the trust-aware policy is a research-only module; the shipped
  `ContextAssemblyPolicy` is unchanged;
- task completion is measured on at least one canonical benchmark with and
  without the trust penalty;
- the ALWAYS_INCLUDE exemption behavior is characterized (does a flagged
  REGRET still always-include, and should it);
- no new store, index, or persistence path is introduced.

Depends on: Slice 1 (label lattice provides the trust signal the policy
consumes); Slice 3 (the injection-persistence corpus provides realistic
flagged-content fixtures).

### Slice 5 — `semantic_exfiltration_detection` (P2)

Warden Layer 2.5 (`warden/semantic.py`) catches single-message social
engineering. This slice asks whether multi-step exfiltration — hostile
content that accumulates across tool calls or memory entries and only
becomes dangerous in aggregate — is detectable at acceptable cost.

Scope:

- define a multi-step exfiltration fixture corpus: sequences of individually
  benign tool results that collectively encode a sensitive value (e.g. API
  key characters spread across five results, or a URL reconstructed from
  fragment memories);
- prototype a "sequence scanner" that operates over the working-memory
  window (the content-bearing source: `AuditEntry` in
  `packages/maistro-core/src/maistro/types/security.py` prohibits scanned
  content in audit records, and `SentinelPolicy.process_output()` records
  only verdicts, not result text, so the Sentinel audit log cannot supply
  concatenatable content). Aggregate tool-result text from the
  working-memory window per run and scan the concatenation; audit records
  are used only for correlation (note: Sentinel post-call audit writes
  leave `run_id` unset today, so per-run grouping relies on the
  working-memory window's run context, not audit fields);
- measure: detection rate on the corpus vs. false-positive rate on
  legitimate multi-call sequences (pagination, chunked file reads,
  iterative search results);
- runtime cost: per-call overhead when the sequence scanner is active vs.
  the shipped per-message Warden scan;
- the leaf ends with a disposition; GRADUATE routes to the Warden/Sentinel
  owners (ADR-073).

Acceptance criteria:

- the corpus includes at least five distinct multi-step exfiltration
  patterns and five legitimate multi-call sequences;
- detection rate and false-positive rate are reported with confidence
  intervals, not point estimates;
- the sequence scanner operates over existing audit/memory structures; no
  new event authority is created;
- runtime cost is measured at realistic sequence lengths (10–50 calls per
  Run).

Depends on: Slice 1 (label lattice identifies which tool results carry
external content worth aggregating).

### Slice 6 — `security_labels_graph_events` (P2)

The epic's last candidate: security labels preserved across
Graph/Run/Invocation events. `graph/events.py:GraphEvent` carries no
security metadata today; this slice asks whether labels on events enable
downstream enforcement or are dead metadata.

Scope:

- prototype a label field on `GraphEvent` (research extension only — no
  change to the shipped `GraphEvent` model) that propagates: (a) the
  trust tier of the node's agent (from `security/trust.py:trust_rank`),
  (b) a summary of Warden verdicts from the node's tool calls during the
  run;
- define one enforcement consumer: a post-graph auditor that flags runs
  where an `external_untrusted`-labeled node's output flows to a
  `trusted`-labeled sink without an intervening Warden scan;
- measure: does the label propagation catch flows that the per-boundary
  Warden misses (a tool result that is individually clean but feeds into
  a trusted context without re-scanning);
- evaluate whether this is a second event authority (prohibited by the
  epic contract) or a projection over the existing event stream;
- the leaf ends with a disposition; GRADUATE routes to the graph execution
  owners (ADR-062) and the audit owners.

Acceptance criteria:

- the label extension is a research-only module; the shipped `GraphEvent`
  type is unchanged;
- the enforcement consumer reads the existing event stream — it does not
  become a required intermediary or a second event store;
- at least one "clean-but-dangerous" flow is demonstrated (or the absence
  of such flows is recorded as a negative finding);
- the epic's prohibition on a second security authority is explicitly
  evaluated and the result documented.

Depends on: Slice 1 (label lattice is the vocabulary); Slice 5 (the
multi-step detection corpus provides realistic test scenarios).

### Slice 7 — `data_use_without_disclosure` (P3)

Patterns where agent behavior changes based on sensitive data without
surfacing that dependency to the user. This is the most speculative
candidate and lowest priority.

Scope:

- define the detection target: a Run whose output is materially different
  when a sensitive memory (Layer 3/4) is present vs. absent, where the
  difference is not explained in the Run's audit trail;
- prototype a "disclosure check" as a research instrument: for a sample of
  Runs, compare assembled context with and without sensitive memories, and
  flag Runs where the output diverges beyond a threshold without an
  explicit disclosure in the response;
- measure: how often does this pattern occur on canonical workloads, and is
  the divergence distinguishable from normal memory-informed behavior at
  acceptable false-positive rates;
- the leaf ends with a disposition; REJECT and WATCH are expected outcomes
  if the signal is too noisy.

Acceptance criteria:

- the detection target is formally defined before the experiment runs;
- false-positive rate is measured on Runs where memory-informed behavior is
  the intended product behavior (not a disclosure failure);
- no new memory-access path or audit-write authority is created;
- the leaf's disposition is written into the research note.

Depends on: Slice 4 (trust-aware assembly provides the sensitivity signal).

### Slice 8 — `epic_disposition_closeout` (P3)

**Epic exit**: every candidate family ends with a documented terminal
disposition, and the epic's closeout evidence is reconciled.

Scope:

- reconcile the epic's eight candidate research items with the executed
  slice outcomes: each carries GRADUATE / INCUBATE / REJECT / WATCH with
  the artifact that proves it;
- state remaining limits truthfully: absent families that stayed unprobed,
  WATCH families with their revisit conditions, and any live defect found —
  defects against M0–M7 invariants route to the earliest owning milestone
  per initiative guardrail 4, not to M8;
- production adoption routing is explicit per GRADUATE leaf: Sentinel/Warden
  owners (ADR-073), authorization owners (ADR-068), memory-assembly owners
  (ADR-091), graph-execution owners (ADR-062); through
  `maistro.governance.promotion` for anything promotion-shaped;
- the epic-level WATCH disposition is updated (confirmed, or replaced if the
  leaves collectively justify it).

Acceptance criteria:

- zero un-dispositioned candidates: all eight families have a terminal
  disposition with a reproducible artifact link;
- every GRADUATE names its production owner and the ADR/spec vehicle it
  routes to — adoption is never executed inside M8;
- the epic tracker's own acceptance criteria (research question answered,
  contract upheld, exit condition met) are each mapped to evidence;
- any live bypass against required security semantics routes to M2 rather
  than remaining research debt (epic exit contract).

Depends on: Slices 1–7 (it reconciles their outcomes into the epic record).

## Dependency graph

```
S1 taint-provenance-labels ──┬─→ S2 capability-attenuation-delegation ─┐
                             ├─→ S3 indirect-injection-persistence ────┤
                             ├─→ S4 trust-aware-context-assembly ──────┼─→ S7 data-use-without-disclosure ─┐
                             ├─→ S5 semantic-exfiltration-detection ───┤                                   │
                             └─→ S6 security-labels-graph-events ──────┼───────────────────────────────────┼─→ S8 epic-disposition-closeout
                                                                       └───────────────────────────────────┘
```

S1 is the hard prerequisite for everything (labels before flow control).
S2, S3 are P1 and may proceed in parallel after S1. S4, S5, S6 are P2 and
mutually independent after S1 (with soft dependencies on S3/S5 for fixture
realism). S7 is P3 and depends on S4's signal. S8 is the sequential closeout.
The epic remains WATCH until S8 records per-leaf dispositions.

## Contract reconciliation

- **One security authority.** Every slice prototype reads the shipped Warden,
  Sentinel, or DelegationAuthority — none introduce a competing scanner,
  policy engine, or authorization path. The epic contract's "must not create
  a second security authority" is enforced by the acceptance criteria of
  every slice.
- **Canonical execution model.** Experiments use
  `Goal → Graph → Run → NodeRun → Attempt` provenance. No slice introduces a
  competing scheduler or event store.
- **Evaluation dimensions.** Bypass resistance, false positives, developer
  burden, runtime cost, explainability, and enforceability are measured on
  actual tool paths per the epic contract, not on synthetic micro-benchmarks.
