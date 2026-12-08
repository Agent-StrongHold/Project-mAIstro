# Issue #2711 — round 2 (implement): D4 commercial-ownership record

Branch `auto-2711-2711-decide-commercial-ownership-between-maistro`.
Base `157f1360dd2ea5e87f355ffbc5860223e2914f6e`; incoming head
`793abe68a64c6b09904105ef859d4c8bb42e5ae2` (round 1's draft ADR, committed but never
validated — that job died on a provider rate limit, not on a check).
This round's commits: `b6c674f345` on top of `793abe68a6`.

## What round 1 left, and what was missing

Round 1 landed the decision record itself (Decisions 1–7) plus the `ADR-INDEX.md`,
`DECISION-BACKLOG.md` and `OUT-OF-SCOPE.md` anchors. Nothing had been verified, and three
of the issue's demands were answered only in prose:

1. **"cross-repo issue placement and event/API boundaries"** had no per-issue answer — a
   reader still had to infer which of #2714/#2715/#2716/#2717/#2718/#2723/#2725/#2726 lands
   where.
2. **No evidence the boundary holds in reachable production behavior.** The record asserted
   "no commercial dependencies in graph runtime" and "one commercial ledger"; neither claim
   was checked against the tree.
3. **"unresolved choices remain open"** (definition of done) had no list, so a reviewer could
   not tell what the owner still has to rule on, and the record's own claims about the live
   GitHub hierarchy were unverified.
4. **The boundary was prose.** develop's own M7 decomposition (#2727, `origin/develop` at
   `b6fde2b834`, two commits past this lane's base and *not* merged in) states Slice 1's
   acceptance as "graph-runtime exclusion is stated as an executed constraint, not prose". That
   is a gate-shaped requirement this lane can meet, so it now does — see below.

## Changes (docs/adr only)

`docs/adr/ADR-120826-2711-commercial-ownership-between-maistro-and-stronghold.md`

- **Ownership matrix** — one row per affected M7 issue: commercial-state owner, the engine
  authority it builds on, and the repo the work lands in. The record's own AC table now points
  each #2711 criterion at the concrete section that answers it.
- **Boundary evidence** — file:line anchors, all re-checked in this worktree (below).
- **Unresolved choices + ratification procedure** — seven items, including the native
  GitHub hierarchy gap for #2711 and the fact that this lane cannot mutate GitHub.
- **Front matter** now declares `contracts: [boundary, cross-service]` and cites
  `packages/maistro-core/tests/agents/test_coin_ledger_conformance.py`, so the seams the
  record names are test-anchored rather than bare assertions.
- Corrected one citation: spend governance is ADR-054 (budgets) + ADR-085 (quota veto);
  ADR-068 governs the admission path, not budgets.

## Executed constraint (this round's second deliverable)

develop gained `docs/planning/epic-2704-slices.md` (#2727, landed after this lane's base) whose
Slice 1 acceptance says the ownership record must make "graph-runtime exclusion ... an executed
constraint, not prose". Round 1's record asserted it in prose only, so it is now executed:

`packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py` (4 cases, wired into
the already-blocking Pillar 7 step `uv run pytest packages/maistro-core/tests/fitness`):

- no module in the execution/admission spine (`maistro/graph`, `scheduling`, `runs`, `tasks`,
  `orchestrator`) imports `maistro.protocols.coins` or names `CoinLedger`/`charge_usage`, with a
  populated-corpus guard so the scan cannot pass on an empty directory;
- no production module under `packages/*/src` or `packages/hive-conductor/backend` defines a
  concrete `charge_usage`, while asserting the `CoinLedger` protocol declaration still exists — a
  renamed seam fails rather than silently passing;
- two planted-regression cases run the same detectors over synthetic trees.

Non-vacuity was proved by experiment, not by argument: a copy of the real `maistro/graph` tree
with one planted `from maistro.protocols.coins import CoinLedger` module reported
`{'trial_gate.py': ['line 1: imports maistro.protocols.coins', 'line 3: names CoinLedger']}`, and a
copy of `maistro/` with a planted `class LocalCoinLedger: async def charge_usage(...)` reported
`['coins.py', 'local_coin_ledger.py']` (the protocol appears in the copy because the exclusion is
by canonical path — which is what keeps the real scan honest). Against the untouched tree both
scans report nothing, and the directory runs 51 passed in ~20s with `--timeout=30`.

`docs/testing/inventory-notes/commercial-ownership-boundary-fitness.md` records
`packages/maistro-core/tests: +4`. The note is load-bearing, verified both ways: with it,
`check-suite-inventory.py --suite packages/maistro-core/tests` prints
`ok packages/maistro-core/tests: 19949` and exits 0; with the note moved aside it exits 1. The note
was then restored (`ls` confirms it in place).

No ledger/grant file was touched.

## Anchors verified (not inherited from round 1)

| Claim | Probe | Result |
| --- | --- | --- |
| `CoinLedger` is a protocol, not an engine-side money store | `grep -rn "class CoinLedger" packages/*/src` | `packages/maistro-core/src/maistro/protocols/coins.py:67`; injected at `agents/factory.py:600`, `agents/base.py:252` |
| no concrete implementation ships | `grep -rn "def charge_usage" packages/*/src packages/*/tests` | only `protocols/coins.py:77` in src; every other hit is a test double |
| exactly one charge call site, Run-derived key | `grep -rn "\.charge_usage(" packages/*/src` | `agents/base.py:1257`, `charge_key = context.run_id or None` (`:1256`) |
| graph runtime is commercial-free | `grep -rni "balance\|subscription\|entitlement\|protocols.coins" .../maistro/graph` | 0 hits; the only quota import is `graph/nodes/rsi_quota_pace_trigger.py:45` (usage evidence) |
| `quota/billing.py` is not money | read module docstring | cycle bucketing for provider spend (`quota/billing.py:1`), consumed by `quota/recorder.py:75` `CanonicalInvocationUsageRecorder` (#718) |
| server-side issue bodies match the matrix | job `dispatch-context.json` sources #2715–#2718, #2723 | each names #2711 as an existing contract/dependency; #2718 asks for the billing-period boundary and #2717 for tie-break/expiry — recorded as unresolved, not guessed |
| #718 / #827 contracts are closed | dispatch sources `issues/718`, `issues/827` | both `closed` |
| native hierarchy for #2711 is unreconciled | dispatch sources `issues/2711/parent` = `None`, `sub_issues` = `[]`, `blocked_by` = `[]` | stated as #2503's scope |
| cited ADRs exist | `ls docs/adr/ADR-{019,031,054,055,068,084,085,097,081226-a66b,083026-56ee,100826-c0e1}*.md` | all present |

## Validation battery (all run in this worktree, `uv run`)

| Gate | Command | Outcome |
| --- | --- | --- |
| registry front-matter + DAG | `python -m maistro_registry.cli lint . --strict` | 455 files, **0 errors, 0 warnings**, 0 dangling/cited-test-path findings, 199 test-evidence debts (unchanged from base) |
| lifecycle machine (ADR-097) | `python tools/lint_lifecycle.py` | pass, baseline 0 accepted |
| index agreement (#379) | `python scripts/check-adr-index.py` | `OK: every ADR-INDEX row agrees with its ADR's front matter` |
| body status language (#387) | `python scripts/check-adr-status-language.py` | `ok: 0 … no new ones, none stale` |
| governing citations (#374) | `RATCHET_BASE_REV=157f1360dd… python scripts/check-citation-status-provenance.py` | `OK: 0 citation exception(s)`, candidate `b6c674f3456a` |
| AC-state ratchet + mandate | `python scripts/check-ac-state.py --run-tests --ratchet --mandate 157f1360dd…` | acceptance/chain/decision mandate **OK** (0 criteria added, 0 absent links, 0 decisions materially rewritten); ratchet reports one failure — see below |
| actual-base guard | `GITHUB_EVENT_NAME=merge_group … check-ac-state.py --run-tests` | `OK: candidate preserves the actual measured AC-state of base 157f1360dd2e` |
| backlog consistency | `python scripts/check-backlog-consistency.py` | OK, 167 items |
| doc links | `python scripts/check-doc-links.py` | 3905 files, 0 broken relative links |
| lint / format | `ruff check .`, `ruff format --check .` | `All checks passed!`, 7770 files already formatted |
| fitness (Pillar 7) | `pytest packages/maistro-core/tests/fitness -q --timeout=30` | 51 passed (47 before this lane) |
| registry test suites | `pytest tests/tools/registry tests/tools/test_lint_lifecycle.py packages/maistro-registry/tests tests/test_check_adr_index.py tests/test_check_ac_state.py -q` | 364 passed |
| suite inventory | `python scripts/check-suite-inventory.py --suite packages/maistro-core/tests` | ok, 19949 node IDs match baseline + recorded deltas |
| suite inventory, unscoped | `python scripts/check-suite-inventory.py` | **environment-limited**: fails to collect `packages/maistro-ext-harness/tests` (`ModuleNotFoundError: No module named 'maistro_ext_harness'`) and `extensions/reference-gallery/.../gallery-renderer-pack` (`No module named 'gallery_renderer_pack'`) — packages absent from this worktree's venv, untouched by this lane |
| cited suite | `pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -q` | 8 passed |

## The one red gate is pre-existing, not this lane's

`check-ac-state.py --ratchet` reports
`design_coverage: 41.5529 falls below the floor of 46.1598`.

Evidence that this lane cannot have caused it and cannot legitimately fix it:

- The diff is `docs/adr/*` only, and the new ADR is **`Proposed`**. `design_coverage` is
  computed only over `DECISION_TAKEN = (Accepted, Fully Specced, Implemented)`
  (`scripts/check_ac_state_impl.py:166`, `:868`), so a Proposed record is excluded from the
  denominator by construction. Verified: taken ADR files = 170 at base **and** at head
  (enumerated from `git ls-tree 157f1360dd` front matter vs the worktree), and the report row
  for `ADR-120826-2711` reads `declared_status: Proposed, tier: unmeasured`.
- The **actual-base guard** measures base `157f1360dd2e` with its own code in this same
  environment and reports `OK: candidate preserves the actual measured AC-state of base` — i.e.
  the base also measures 41.5529 here. The floor is unattainable at base in this sandbox.
- Mechanism: `_passing_in_root` tolerates failing tests (`scripts/check_ac_state_impl.py:604`,
  `returncode in (0, 1)`) and counts
  only *passing* AC ids, so criteria whose tests need Postgres/Redis/services never reach the
  `reachable` rung locally. 87 of 170 taken decisions score zero here. The banked
  46.1598 came from a CI run with services (`quality/ac-state-notes/auto-2315-*.json`), whose
  other counters (`31 / 76 / 7 / 2 / 137 / 0`) match this local run exactly — only the
  test-sensitive aggregate differs.
- Repairing it would mean banking/raising a floor in `quality/ac-state-notes/` or adding a
  grant, which this role may not do ("No ledger/grant edits in ordinary implementation PRs"),
  and a floor raise takes two merges anyway.

Residual risk: if CI's `design_coverage` on develop is genuinely 41.55 rather than 46.16, the
`acceptance-state ratchet + mandate` job is red for every PR and this lane inherits that. Read
the CI log before touching this lane's code; the fix belongs to whoever owns the stale note.

## Why this record stays Proposed

The record stays **Proposed** on purpose: epic #2704 says "Decisions must be ratified before
affected implementation, not guessed by the Fleet", and ratification is the owner's act, so
issue #2711's definition of done ("owner-ratified … unresolved choices remain open") cannot be
completed by an implementation lane. Round 1's reasoning is unchanged and still correct; an
`Accepted` record with no implementing spec would additionally move `adrs_without_implementing_spec`
and `design_coverage`, which this lane may not grant or bank.

## Residual risks

1. The `design_coverage` floor above: if CI's develop measurement really is 41.55 rather than
   46.16, the `acceptance-state ratchet + mandate` job is red for every PR and this lane inherits
   it. Read the CI log before touching this lane's code.
2. The record stays **Proposed**, so #2711 cannot close from this lane; AC 1's ratification half is
   an owner act (epic #2704: "Decisions must be ratified before affected implementation, not
   guessed by the Fleet"). The record now carries the exact procedure and the open list.
3. The seven open items are deliberate non-decisions. If the owner reads them as shirking rather
   than scope, item 2 (billing-period boundary) and item 3 (attribution tie-break/expiry) are the
   ones that could reasonably be pulled into D4 instead of #2709/#2717.
4. `check-suite-inventory.py` unscoped cannot run here (two suites' packages are not installed in
   this worktree's venv), so only the touched suite was verified against the recorded inventory.
5. This branch is 2 commits behind `origin/develop` (#2727, #2729 planning docs). They were read,
   not merged: the incoming block was a provider rate limit, not a develop-sync conflict, and the
   merge queue can take the trivial union (their paths are disjoint from this lane's).
