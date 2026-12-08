# Issue #2726 ([M7][B8] adoption funnel / paid-retention referral economics) — BLOCKED validation record

> **Superseded (round 8).** The blocker recorded below — the absent commercial
> production path — no longer holds: develop `e074944a` merged B3 (#2735),
> B6 (#2736) and D2 (#2731). The current AC-by-AC evidence, the two findings
> that fail against the merged path, and the economics record are in
> [`issue-2726-certification-evidence.md`](issue-2726-certification-evidence.md).
> The rounds below are kept as the history of why certification could not
> execute before that merge.

## Current bounded review — job `764301f90ae24efda1858875738a691c`

- Frozen scope: issue **#2726 only**, at candidate
  `c3ec444f1d7991d739c91bcaf8a08e03798df799`; supplied comparison base
  `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`. Evidence source:
  `dispatch-context.json`, captured `2026-12-08T07:31:51.778797+00:00` in this job's directory.
  Dependency descriptions are context, not additional implementation assignments. No live GitHub
  queries or develop refresh are part of this review.
- File scope: this validation record only. Architecture and adjacent production/tests will be
  inspected read-only; no commercial authority, speculative economics, or mock-only E2E will be
  introduced. No tests added, so no test-inventory delta is owed.
- Salvage: initial `git log --oneline -20` and `git diff --stat` found prior committed validation
  records and **no uncommitted work**. The supplied prior result reports BLOCKED on absent
  production dependencies, not a develop-sync conflict. Repeated retries cannot supply those
  dependencies. This round will verify the concrete blocker once, preserve all history, and stop.
- Driver-log check: the initial job-directory listing contains **no `check-*.log` files**. Prior
  check claims are not accepted as current evidence; focused checks will be executed locally.
- Ambiguity: earlier sections mix historical SHA-specific observations with later edits. Treat
  them as historical only; this section supersedes them for this candidate. In particular, the
  existing merged `docs/planning/epic-2704-slices.md` is not absent, and the old suggested
  "30-day" E2E boundary is not ratified policy: the billing-period boundary remains a decision
  dependency and must not be guessed by B8.

### Executed evidence at `c3ec444f1d7991d739c91bcaf8a08e03798df799`

**BLOCKED.** The local production target is still absent; passing substrate tests below do not
certify commercial behavior. This is not a scanner failure to repair by inventing product code.

- Read `AGENTS.md`, Accepted ADR-081226-a66b (canonical Run/NodeRun/Attempt),
  ADR-100826-c0e1 (Run charge identity; provider quota is separate), and ADR-120326-b51e
  (canonical Workspace/Project composition). Read `maistro/protocols/coins.py` and its adjacent
  `test_coin_ledger_conformance.py`. That protocol exposes **usage charging**, not referral
  qualification/payout. The test adapter is in-memory, not a deployed commercial ledger.
- Reconciliation: `docs/planning/epic-2704-slices.md:302` defines B8 as certification of Slices
  2–6, not implementation of its dependencies. Its decision-before-delivery invariant forbids
  guessed policy. B8 will not reinterpret the Run-scoped usage-charge protocol as referral
  authority or introduce a competing store/scheduler to fill the gap.
- Executed a Python `pathlib`/regex survey over **1,395 production source files** (`.py`, `.ts`,
  `.tsx`, `.sql`) in `packages/*/src` plus `packages/hive-conductor/backend`, excluding `tests`,
  `node_modules`, `__pycache__`. Each of `referral`, `ref_code`, `reward_eligib`,
  `qualifying_payment`, `settle_referral`, `trial_entitlement`, `paid_activation`, `opt_out`,
  `full_month` returned **0 files**. All **81** `alembic/versions/*.py` files returned **0 hits**
  for `referral|trial|reward` (case-insensitive). This corroborates absence in this candidate,
  not a claim about unmerged branches or sibling repositories.
- Inspected route-registration lines in `packages/maistro-server/src/maistro_server/main.py`
  (`1061–1103`) and `packages/hive-conductor/backend/main.py` (`399–505`), including optional
  feature registration. Neither composes an adoption/trial/referral router. Combined with the
  production-source survey, there is no local full-funnel path to exercise. A deployed external
  commercial ledger and cross-repo conformance remain **UNVERIFIED**; no production E2E ran.
- Graph import-name scan over `packages/maistro-core/src/maistro/graph/**/*.py` using
  `(import|from).*(coin|ledger|settle|referral|payment|billing|trial)` found only
  `durable_runs/stores.py:24` importing `settle_open_node_run` from canonical Run lifecycle, plus
  two prose matches (`canonical_store.py:605`, `agent_delegate_remote.py:989`). These are not
  commercial imports. This limited structural observation is not certification of the missing
  integrated path or transitive dependencies.

| Acceptance criterion | Current executed evidence / remaining gap |
| --- | --- |
| Production E2E proves no reward before full paid month | **UNVERIFIED**: source/migration/route survey finds no qualification or reward path to drive. No initial-payment or full-month E2E is claimed. |
| No duplicates under concurrent or replayed events | **UNVERIFIED**: no referral settlement endpoint/adapter in this candidate. Existing usage-charge conformance tests do not prove production referral uniqueness. |
| Self-referral, refunds, chargebacks and early cancellation tested | **UNVERIFIED**: absent attribution/qualification/reversal path; no meaningful negative referral test can execute here. |
| Tenant opt-out respected | **UNVERIFIED**: no integrated tenant commercial-promotion boundary to exercise; registration-policy tests are not promotion-policy evidence. |
| Record exact evidence and economics, no graph-runtime commercial dependency | Candidate and commands recorded here; import-name scan found no commercial graph imports. **UNVERIFIED overall**: no realized referral transactions/cost report, ratified reward economics, privacy-safe funnel report, or authoritative commercial-ledger integration in this candidate. |

### Validation outcomes (run locally, not inherited)

All commands ran in the assigned worktree, with 1,200-second timeouts for validation batches:

| Command | Outcome |
| --- | --- |
| `uv run ruff check .` | PASS: all checks passed |
| `uv run ruff format --check .` | PASS: 7,768 files already formatted |
| `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py packages/maistro-core/tests/auth/test_oauth.py packages/hive-conductor/backend/tests/test_registration_policy.py -x -q` | PASS: 110 passed in 14.75s; pytest-asyncio fixture-loop deprecation and anyio `CallSpec2` warning only |
| `uv run python scripts/check-suite-inventory.py` | PASS: 21 suites match; 39,759 unique identities, no duplicate evidence |
| `git diff --check` | PASS |

No tests, inventory baselines, grant/quality ledgers, production files, or runtime authorities were
changed. The sole changed file is this record. No GitHub mutations or live re-enumerations occurred.
Prior rounds' dependency/PR states are historical, not fresh claims in this review.

Checkpoint: **checked 1, done 0, skipped 0, errors 0; blocked 1**. Next: dispatch B8 only against
a candidate containing the integrated B1–B7 path and ratified D1–D4 contracts (including the
billing-period boundary, authoritative owner, economics and reversal policy). Then add meaningful
production-path positive/adversarial E2E and its required inventory note; execute privacy-safe
funnel/economics and cross-repo ledger conformance checks. Do not certify from these 110 substrate
tests or redispatch solely because this evidence note changed.

## Historical rounds (preserved; not current verification)

- Candidate SHA: merge commit of `f45bb9266a952374c94c91d83113657f8f17d528` (develop) into
  `8f6f50da701bda770652059fe0609d641d2c98b1` (round 3 head); round 4 — rounds 1–3 recorded the same
  verdict at `157f1360dd` / `45ab1d174a` / `fb6e0603bf` / `8f6f50da70`.
- Develop base: `f45bb9266a952374c94c91d83113657f8f17d528` — re-fetched 2026-12-08 (round 4).
  Develop advanced one commit since round 3 (`f45bb9266a`: docs/planning epic-2704 decomposition,
  gate-neutral planning artifact). Merged cleanly into this branch; no conflict.
- Date: 2026-12-08 (round 4)
- Verdict: **BLOCKED — the certification target does not exist in the merged tree at this SHA**
- Lane: `auto-2726-2726-certify-adoption-funnel-and-paid-retention` (no code changes; this note is the
  only artifact. No test added ⇒ no `inventory-delta` owed; `scripts/check-suite-inventory.py` is
  unaffected by this branch.)
- GitHub state captured from the dispatch context (`26` API calls, `2026-12-08T05:48:31Z`) plus
  read-only `gh api` re-verification at ~`05:55Z`. No GitHub mutations were made by this lane.

## Corrections to the round-1 record (this file, committed at `45ab1d174a`)

Two claims in the round-1 text were stale or wrong and are corrected here; the *conclusion* is
unchanged and is now backed by re-executed evidence.

1. **Phantom precedent citation.** Round 1 cited
   `docs/testing/issue-2724-blocked-validation-157f1360d.md` as prior art. **No such file exists in
   this repository** (`find . -name '*2724*'` → only `.ruff_cache`/`.hypothesis` noise;
   `grep -rl 2724 docs/testing` → only this file). Issue **#2724 does exist**
   (`[M3][A10] Certify external interaction production lifecycle and adversarial security`, state
   **open**) and is structurally the same shape of certification issue blocked on its own A-ladder,
   but there is no tree artifact of a prior BLOCKED record to point at. The precedent claim is
   withdrawn; the reasoning stands on its own evidence below.
2. **"no linked PRs / 0 comments" is obsolete.** At capture time #2726 has **4 comments** — all
   `maistro-progress` lifecycle markers (jobs `e942a4a7` started→blocked at `157f1360dd`; jobs
   `f01a192f` and `22b8dc88` started at `45ab1d174a`), no substantive guidance — and
   `linked_pr_heads: {}`, i.e. **still no PR for B8 itself**. But the sibling ladder is no longer
   empty: seven M7 PRs are now open (table below; round 3 adds draft **#2736** for B6). B8 is still
   blocked because **none of them is merged** — `origin/develop` has not moved past `157f1360dd` —
   and **B1 (#2714), B2 (#2715), B4 (#2716) and D4 (#2711) still have no PR at all**.

## Why blocked (re-verified, not inherited)

Issue #2726 certifies the M7 funnel end to end: invitation → resolution → optional trial → paid →
one full paid month → reward eligibility → exactly-once settlement through the authoritative
commercial ledger. Its declared dependencies are **#2714 (B1), #2715 (B2), #2716 (B4), #2717 (B5),
#2718 (B6), #2723 (B7)**, plus the additional certification dependency **#2725 (B3)**, all gated on
the owner decision records **#2708 (D1), #2709 (D2), #2710 (D3), #2711 (D4)**.

| Dependency | Issue state | Implementing PR | Merged? | B8 impact |
| --- | --- | --- | --- | --- |
| D1 trial duration/credits (#2708) | open | #2730 (draft, ADR-120726-a70e + `maistro/policy/trial.py`) | **no** | entitlement semantics unratified |
| D2 reward amount/unit (#2709) | open | #2731 (ADR-120826-5aba) | **no** | *economics to record are undefined* |
| D3 lifetime-tier interaction (#2710) | open | #2733 (ADR-120826-d3e5) | **no** | qualification rule unratified |
| D4 commercial ownership (#2711) | open | **none** | **no** | no "authoritative ledger" to certify against |
| B1 progressive conversion (#2714) | open | **none** | **no** | no conversion entry point |
| B2 trial/promo entitlements (#2715) | open | **none** | **no** | no entitlement enforcement |
| B4 tenant branding/promotion policy (#2716) | open | **none** | **no** | tenant opt-out surface absent |
| B5 referral attribution (#2717) | open | #2732 (draft, `maistro/workspaces/referral_attribution/*`, migration `076_referral_attribution.py`) | **no** | no attribution records |
| B6 full-month qualification (#2718) | open | #2736 (draft, opened after round 2) | **no** | no qualification rule |
| B7 exactly-once settlement (#2723) | open | #2728 (`backend/services/referral_ledger.py`, `routes/referrals.py`, `models/referral.py`) | **no** | no settlement path |
| B3 post-interaction trial offer (#2725) | open | #2735 (`maistro/adoption/*`, `maistro_server/api/adoption.py`) | **no** | no promotion surface |

All six PRs are `base: develop`, `state: open`, `merged_at: null` (verified per-PR via
`gh api repos/Agent-StrongHold/Project-mAIstro/pulls/{2728,2730,2731,2732,2733,2735}`).

Tree survey at this head (independently re-run, not inherited):

- `grep -ril "<term>" packages/*/src packages/hive-conductor/backend` → **0 files** for each of
  `referral`, `ref_code`, `referral_code`, `reward_eligib`, `qualifying_payment`, `full_month`,
  `settle_referral`, `trial_entitlement`, `paid_activation`, `opt_out`.
- Repo-wide source sweep (`*.py,*.ts,*.tsx,*.sql,*.md`, excluding `.venv`) for `referral` → **the
  only hit is this note**.
- `alembic/versions/` → **81 files**, **0** mentioning `referral`, `trial` or `reward`. (The
  referral migration, `076_referral_attribution.py`, exists only on PR #2732's branch.)
- Round-3 precision fix: the literal token `promotion_policy` appears **nowhere** in the source tree
  (the round-2 phrasing "the 4 `promotion_policy` hits" over-claimed). The optimizer files
  (`packages/hive-conductor/backend/services/optimizer{,_candidates}.py`) do contain `promotion`
  (24× in `optimizer.py`), and every usage is canonical *candidate/version* promotion (#116/#2501
  graph-node promotion), not trial promotion. Conclusion unchanged, wording corrected.
- `packages/maistro-core/src/maistro/extensions/attribution.py` is M9-I1 extension-provenance
  attribution (extension identity → effect). Different concern, no payout semantics.
- `docs/planning/epic-2704-slices.{md,json}` is **absent at this SHA** (confirmed with
  `git ls-tree -r --name-only HEAD | grep epic-2704` → empty); it lives on
  `origin/auto-2704-2704-decomposition` (commit object `99759f94fb…` resolves). Slice 7 of that plan
  defines B8 as **re-certification of Slices 2–6**, i.e. B8 is by construction last and derivative.

Certifying here would mean either (a) writing "E2E evidence" against a production path that does not
exist — fabrication — or (b) implementing B1–B7 and ratifying D1–D4 inside the B8 lane, which breaks
"one issue per lane / no parallel authority" against seven concurrently running sibling lanes and the
"decisions before delivery: implementation must not bank guessed values" invariant. Neither is
acceptable, so this round ships evidence quality instead of fake coverage.

## AC-by-AC status at `45ab1d174a`

| AC (issue #2726) | Status | Why, and what makes it executable |
| --- | --- | --- |
| Production E2E proves no reward before full paid month | **UNVERIFIED — cannot execute** | No qualification or payout code in the merged tree (greps above). Needs B6 (#2718, no PR) + B7 (#2723 → PR #2728) merged. |
| No duplicates under concurrent or replayed events | **UNVERIFIED — cannot execute** | No settlement idempotency surface merged; the conformance tests that would prove it are on unmerged PR #2728 (`backend/tests/test_referral_settlement.py`). Needs B5 + B7 merged. |
| Self-referral, refunds, chargebacks, early cancellation tested | **UNVERIFIED — cannot execute** | No referral relationship model or reversal reconciliation merged. Needs B5 (#2732) + B6 + D2/D3 ADRs (#2731, #2733). |
| Tenant opt-out respected | **UNVERIFIED — cannot execute** | No tenant promotion policy surface merged. Needs B4 (#2716, no PR). |
| Record exact evidence and economics; no graph-runtime commercial dependency | **UNVERIFIED** | Economics are undefined until D1–D4 are ratified (D4 has no PR at all). The graph-runtime purity clause is *owned by B7*, not B8: PR #2728 already carries the structural assertion (its `test_referral_settlement.py` header cites "AC5: Cross-repo conformance — commercial logic outside core graph runtime" and adds `test_referral_ledger_does_not_import_provider_usage`). B8 re-asserts it over the merged tree; duplicating it now would create two authorities for the same invariant. |

Definition of done ("merged production path, AC-by-AC evidence at candidate SHA") is unreachable at
this SHA because there is no merged path to point the evidence at.

## Substrate health at this SHA (re-executed here — sanity, not certification)

| Command | Result |
| --- | --- |
| `git fetch origin && git rev-parse origin/develop` | `157f1360dd…` — branch base is current; nothing to merge |
| `uv run ruff check .` | **All checks passed!** |
| `uv run ruff format --check .` | **7767 files already formatted** |
| `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py packages/maistro-core/tests/auth/test_oauth.py packages/hive-conductor/backend/tests/test_registration_policy.py -q` | **110 passed** in 14.16s (= 8 #827 coin-ledger identity + 45 #491 OAuth linker + 57 #313 registration policy), single benign `PytestRemovedIn10Warning` from `anyio`'s plugin |

These are the contracts B1/B5/B7 must build on (`maistro/protocols/coins.py`, `maistro/auth/oauth.py`,
`packages/hive-conductor/backend/services/registration_policy.py`) and they are green. None of them
implements referral economics.

## Unblock contract (mechanical — for the next B8 round)

1. Ratify the decision records: merge #2730 (D1), #2731 (D2), #2733 (D3), and open+merge a D4 PR for
   #2711 (commercial ownership → which ledger is authoritative). Until D2 merges, "realized referral
   cost / reward eligibility" has no defined unit and cannot be recorded.
2. Merge the implementation ladder into develop: #2735 (B3), #2732 (B5), #2728 (B7), #2736 (B6), and
   new PRs for B1 (#2714), B2 (#2715), B4 (#2716).
3. Re-dispatch B8 against the resulting SHA `X`. Then, and only then, execute and record:
   - Positive E2E on a production-shaped deployment (compose Postgres + the merged referral routes):
     interaction → resolution → trial offer → paid activation → 30-day qualifying month → single
     settlement; capture the exact reward amount/unit from the ratified D2 ADR in the evidence.
   - Negative E2E: reward refused before the full paid month; self-referral refused; refund,
     chargeback and early-cancellation reversal reconciliation; tenant opt-out suppression.
   - Concurrency/replay injection proving exactly-once settlement, exercising the merged #827
     `charge_key` identity contract (client-influenced ids must not suppress or duplicate a
     settlement), plus `check-reachability.py` / `check-promotion-surface.py` gates over the diff.
   - Structural assertion over the shipped tree that `packages/maistro-core/src/maistro/graph/**`
     imports no commercial/settlement module (inherited from B7's check, re-run at candidate SHA).
   - Privacy-safe reporting test: funnel metrics carry no protected interaction payload.
   - AC-by-AC table with the exact candidate SHA and CI run ids, in this file's successor note.

## Round-3 re-verification (2026-12-08, at `fb6e0603bf`)

Re-executed, not inherited. This job's driver produced **no `check-*.log` files** in the job
directory, so every check below was run locally at the candidate head.

- `git fetch origin develop && git rev-parse origin/develop` → `157f1360dd…` — unchanged; branch
  already contains it (`git log` shows `fb6e0603bf → 45ab1d174a → 157f1360dd`). No sync conflict.
- PR states from the round-3 dispatch snapshot (captured `2026-12-08T06:11Z`, postdating the last
  BLOCKED marker at `05:54Z`): #2728 (B7), #2730 (D1, draft), #2731 (D2), #2732 (B5), #2733 (D3),
  #2735 (B3), #2736 (B6, draft) all `state: open`, `base: develop`, none merged; B1/B2/B4/D4 still
  PR-less. Authoritative merge check: develop tip itself has not moved.
- Tree survey re-run at this head: `referral`, `ref_code`, `referral_code`, `reward_eligib`,
  `qualifying_payment`, `settle_referral`, `trial_entitlement`, `paid_activation`, `opt_out`,
  `full_month` → **0 files** each under `packages/*/src` + `packages/hive-conductor/backend`
  (py/ts/tsx); repo-wide `.py/.ts/.tsx/.sql/.md` sweep for `referral` → **the only hit is this
  note**. `alembic/versions/` → **81 files, 0** mentioning `referral`/`trial`/`reward`.
- Structural graph-purity re-assertion (B7 owns the invariant; B8 observes it over the merged tree):
  `grep -rnE '(import|from).*(coin|ledger|settle|referral|payment|billing|trial)' --include='*.py'
  packages/maistro-core/src/maistro/graph/` → only a docstring (`private ledger`) and
  `settle_open_node_run` / "settled" NodeRun-lifecycle calls in `durable_runs/` — canonical
  execution-model settlement, **no commercial import**.
- `uv run ruff check .` → **All checks passed!**
- `uv run ruff format --check .` → **7767 files already formatted**
- `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py
  packages/maistro-core/tests/auth/test_oauth.py
  packages/hive-conductor/backend/tests/test_registration_policy.py -q` → **110 passed** in 12.12s
  (8 #827 + 45 #491 + 57 #313), single benign `CallSpec2` deprecation warning.
- `uv run python scripts/check-suite-inventory.py` → **ok: 21 suite(s) match the recorded
  inventory** — this branch adds no tests, so no `inventory-delta` note is owed.

Verdict remains **BLOCKED**: the certification target (B1–B7 merged production path plus ratified
D1–D4 economics) still does not exist at this SHA, and nothing has merged since round 2.

## Round-4 re-verification (2026-12-08, at merged head)

Re-executed, not inherited. Previous attempt (job `fe33e50fc`) died on a provider error (429 rate
limit on `zai/glm-5.3-flashx`), not a check failure. Every check below was run locally at the
candidate head.

- `git fetch origin && git rev-parse origin/develop` → `f45bb9266a…` — develop advanced by one
  commit since round 3 (`f45bb9266a`: `docs(planning): decompose epic #2704 (M7) into 7
  decision-gated adoption/referral slices (#2727)`). Merged cleanly into this branch; gate-neutral
  planning artifact (adds `docs/planning/epic-2704-slices.{md,json}`, no product code).
- PR states from the round-4 dispatch snapshot (captured `2026-12-08T07:08Z`): #2728 (B7), #2730
  (D1, draft), #2731 (D2), #2732 (B5), #2733 (D3), #2735 (B3), #2736 (B6, draft), **and new #2741
  (B1, WIP)** all `state: open`, `base: develop`, none merged. **Change since round 3:** B1 now has
  PR #2741 (was PR-less). B2 (#2715), B4 (#2716), and D4 (#2711) still have no PR. All dependency
  issues (#2708–#2711, #2714–#2718, #2723, #2725) remain `state: open`.
- Tree survey re-run at this head: `referral`, `ref_code`, `referral_code`, `reward_eligib`,
  `qualifying_payment`, `settle_referral`, `trial_entitlement`, `paid_activation`, `opt_out`,
  `full_month` → **0 files** each under `packages/*/src` + `packages/hive-conductor/backend`
  (py/ts/tsx). `alembic/versions/` → **81 files, 0** mentioning `referral`/`trial`/`reward`.
- Structural graph-purity re-assertion (B7 owns the invariant; B8 observes it over the merged tree):
  `grep -rnE '(import|from).*(coin|ledger|settle|referral|payment|billing|trial)' --include='*.py'
  packages/maistro-core/src/maistro/graph/` → only a docstring (`private ledger`) and
  `settle_open_node_run` / "settled" NodeRun-lifecycle calls in `durable_runs/` — canonical
  execution-model settlement, **no commercial import**.
- `uv run ruff check .` → **All checks passed!**
- `uv run ruff format --check .` → **7768 files already formatted** (+1 vs round 3 from the merged
  epic-2704-slices.md planning artifact).
- `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py
  packages/maistro-core/tests/auth/test_oauth.py
  packages/hive-conductor/backend/tests/test_registration_policy.py -q` → **110 passed** in 12.21s
  (8 #827 + 45 #491 + 57 #313), single benign `CallSpec2` deprecation warning.
- `uv run python scripts/check-suite-inventory.py` → **ok: 21 suite(s) match the recorded
  inventory** — this branch adds no tests, so no `inventory-delta` note is owed.

Verdict remains **BLOCKED**: the certification target (B1–B7 merged production path plus ratified
D1–D4 economics) still does not exist at this SHA. One new PR appeared (#2741 for B1) but is WIP
and unmerged; all other dependencies are unchanged.

## Round-5 re-verification (2026-12-08, at `5f8cf526fb`)

Re-executed, not inherited. The prior attempt (job `102d1d099237463a85510b68ba7b0ef0`) died on a
provider error (403: `Flint has been retired`) without producing any artifact — the fifth consecutive
no-artifact cycle. This round commits a focused evidence refresh to break the cycle.

- `git fetch origin && git rev-parse origin/develop` → `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`
  — **unchanged since round 4**. No new merges to develop; no dependency has landed.
- Branch head at `5f8cf526fb` (same as round 4), clean working tree, no uncommitted work to salvage.
- Tree survey re-run: `grep -ril "referral\|ref_code\|reward_eligib\|qualifying_payment\|
  settle_referral\|trial_entitlement\|paid_activation\|full_month" packages/*/src
  packages/hive-conductor/backend` → **0 files** for every term.
- `alembic/versions/` at repo root (not `packages/hive-conductor/backend/alembic/versions/`):
  `grep -ril 'referral\|trial\|reward' alembic/versions/` → **0 files**.
- Graph-runtime purity re-assertion: `grep -rnE '(import|from).*(coin|ledger|settle|referral|
  payment|billing|trial)' --include='*.py' packages/maistro-core/src/maistro/graph/` → only
  `durable_runs/stores.py:24` (`settle_open_node_run` — canonical NodeRun lifecycle, not commercial)
  and two prose matches (`canonical_store.py:605`, `agent_delegate_remote.py:989`). **No commercial
  import in the graph runtime.**

| Command | Outcome |
| --- | --- |
| `uv run ruff check .` | **All checks passed!** |
| `uv run ruff format --check .` | **7768 files already formatted** |
| `uv run python scripts/check-suite-inventory.py` | **ok: 21 suite(s) match the recorded inventory**; 39,759 unique identities, 0 duplicates |

Verdict remains **BLOCKED**: develop has not moved since round 4, no dependency PR has merged,
and the certification target still does not exist in this tree. This round's contribution is a
committed evidence refresh (not another uncommitted no-artifact exit). The unblock contract from
round 2 stands: D1–D4 ratification + B1–B7 merge into develop must precede B8 certification.

## Round-6 re-verification (2026-12-08, at `ae1f297a92`) — strategy change: AC5's structural clause made executable

Re-executed, not inherited. Rounds 1–5 each re-verified "no graph-runtime commercial dependency" by
hand with a grep and each recorded BLOCKED. A fifth identical refresh would be a cosmetic change, so
this round decomposed B8 to the one clause that depends on no unratified decision and made it an
executable negative test, per the issue's definition of done ("executable negative and positive tests").

### Blocker re-verified (unchanged)

- `git fetch origin && git rev-parse origin/develop` → `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`
  — **unchanged since round 4**. Branch head `ae1f297a92`, clean tree before this round; nothing to
  salvage and no sync conflict (`git merge-base HEAD origin/develop` = `f45bb9266a`, already merged).
- Dependency PRs from this round's dispatch snapshot (captured `2026-12-08T08:56:10Z`): **every
  dependency now has a PR and none is merged.** B1 #2741, B2 #2743 (new since round 5), B3 #2735,
  B4 #2748 (new since round 5), B5 #2732, B6 #2736, B7 #2728; D1 #2730, D2 #2731, D3 #2733,
  D4 #2745 (new since round 5). All `WIP`, `state: open`. Issues #2704, #2708–#2711, #2714–#2718,
  #2723, #2725 all `state: open`. Round 5's "B2/B4/D4 have no PR at all" is therefore superseded;
  the conclusion is not, because a WIP PR is not a merged production path.
- Tree survey at this head (`.py/.ts/.tsx` under `packages/*/src` + `packages/hive-conductor/backend`):
  `referral|payout|reward_elig|self_referr|chargeback|full_month|trial_entitle|paid_activation|qualifying_payment`
  → **0 hits**. The 48 `trial` hits are evaluation trials (`memory/learnings/gauntlet.py`, `promoter.py`),
  not subscriptions. `alembic/versions` (81 files) → **0** for `referral|trial|reward|payout`.

### New artifact: `packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py`

An architecture fitness function in the established `tests/fitness/` style (AST scan, not regex;
`@pytest.mark.contract("boundary")`; paired planted-violation self-proof). It asserts that no module
under `maistro.graph` imports, **at any scope** (module level, guarded, function-local,
`TYPE_CHECKING`, or via a relative import resolved against `src/`), a module whose path names the M7
commercial surface: referral / reward / payout / billing / invoice / subscription / chargeback /
adoption / trial / entitlement / commercial / credit / coin / promotion, plus the exact
`maistro.protocols.coins` path (ADR-100826-c0e1 coin-ledger **billing** identity; consumed by
`maistro.agents.base`/`factory`, never by graph). It runs as a hard CI step (`quality.yml`, job
`Quality / Architecture fitness`: `uv run pytest packages/maistro-core/tests/fitness -v --timeout=30`).

Deliberately allowed, each with its reason in the module docstring: `maistro.quota.{rate_profile,usage_log}`
(provider quota ledger, distinct per ADR-100826-c0e1 and B7 AC4 — the graph runtime imports both
today, so a naive `quota` rule would have been wrong); `maistro.governance.promotion` (candidate →
active promotion, ADR-082926-65bf; existence-checked exemption); `maistro.credentials.*` and
`maistro.integrations.coinswarm` (whole snake_case words only, never substrings); `settle_open_node_run`
and the canonical "settled" state (names/states, not module paths — and "settlement" is also the M3
external-interaction term, so it is not a commercial marker here).

**Reconciliation with round 2 above**, which declined to add this ("duplicating it now would create
two authorities for the same invariant"): PR #2728's check runs the *other* direction (the referral
ledger must not import provider usage) from an unmerged hive-conductor backend branch. This gate runs
graph → commercial over the merged core tree. Different direction, different tree; neither observes
what the other does. Two assertions of one invariant are not two authorities — an authority decides;
this only refuses.

### Proven to fail on the regression it names

- Planted-violation test (`tmp_path`): seven planted imports (absolute, nested, guarded,
  `TYPE_CHECKING`, function-local, relative `from ...protocols.coins` climbing out of the graph
  package) are flagged; one innocent file using quota ledger, governance promotion, `credentials`
  and `coinswarm` is spared. Flagged set asserted equal to exactly the seven.
- On a `/tmp` copy of the real 89-file graph tree: clean → `[]`; with one planted
  `from maistro.workspaces.referral_attribution import …` plus a `TYPE_CHECKING` coins import →
  `nodes/_planted_regression.py:1 imports maistro.workspaces.referral_attribution` and
  `:3 imports maistro.protocols.coins` → the gate's `assert not violations` **fails**. Worktree
  untouched by this proof (`git status` shows only the two new files).

### Validation outcomes (run locally at this head, not inherited)

| Command | Outcome |
| --- | --- |
| `uv run ruff check .` | **All checks passed!** |
| `uv run ruff format --check .` | **7770 files already formatted** (+2: the test and its inventory note) |
| `PYTHONPATH=packages/maistro-core/src uv run pytest packages/maistro-core/tests/fitness -v --timeout=30` (CI's exact step) | **49 passed** (47 + 2) |
| `uv run python scripts/check-suite-inventory.py --update --suite packages/maistro-core/tests --note issue-2726-graph-commercial-purity` | recorded `packages/maistro-core/tests: +2` |
| `uv run python scripts/check-suite-inventory.py` | **ok: 21 suite(s) match**; 39,761 unique identities (= round 5's 39,759 + 2), 0 duplicates |
| `uv run python scripts/check-test-duplicates.py` | **ok: no byte-identical test files** |
| `git diff --check` | PASS |

No production file, migration, route, quality ledger, grant or `inventory/baseline.json` was
changed. Inventory note: `docs/testing/inventory-notes/issue-2726-graph-commercial-purity.md`.

### AC-by-AC at `ae1f297a92` + this round

| Acceptance criterion | Status |
| --- | --- |
| Production E2E proves no reward before full paid month | **UNVERIFIED** — no qualification or payout path merged (B6 #2736, B7 #2728 open). |
| No duplicates under concurrent or replayed events | **UNVERIFIED** — no settlement idempotency surface merged (B5 #2732, B7 #2728 open). |
| Self-referral, refunds, chargebacks and early cancellation tested | **UNVERIFIED** — no attribution/reversal path merged; D2/D3 economics unratified. |
| Tenant opt-out respected | **UNVERIFIED** — B4 #2748 is now open (WIP), not merged. |
| Record exact evidence and economics; no graph-runtime commercial dependency | **Structural clause: EXECUTED, GREEN, self-proving** via the new fitness function (this round). **Economics clause: UNVERIFIED** — D2 #2731 / D4 #2745 open; no realized referral cost or reward unit exists to record. |

Verdict remains **BLOCKED** on AC1-AC4 and AC5's economics clause: the certification target (merged
B1-B7 path + ratified D1-D4) still does not exist. This round's contribution is the one B8 artifact
that is both independent of that target and required by the definition of done. The unblock contract
from round 2 stands; its step "structural assertion over the shipped tree that
`maistro/graph/**` imports no commercial module" is now `uv run pytest
packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py` and need not be re-derived by hand.

## Round-7 re-verification (2026-12-08, at `0584b9fce8`) -- strategy change: certification readiness made executable

Re-executed, not inherited. Rounds 1-6 each re-verified BLOCKED and either produced no artifact
(rounds 1-5) or one structural test (round 6). A seventh identical BLOCKED record would be cosmetic.
This round adds an executable certification-readiness gate that fails with precise diagnostics
showing exactly which production surfaces are missing, and will auto-pass once the dependency PRs
merge. This breaks the no-artifact cycle and provides a durable CI signal.

### Blocker re-verified (unchanged)

- `git fetch origin && git rev-parse origin/develop` -> `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`
  -- **unchanged since round 4**. Branch head `0584b9fce8` (round 6's commit), clean tree.
- Dependency PRs from this round's dispatch snapshot (captured `2026-12-08T09:25Z`):
  **every dependency now has a PR and none is merged.** B1 #2741, B2 #2743, B3 #2735,
  B4 #2748, B5 #2732, B6 #2736, B7 #2728; D1 #2730, D2 #2731, D3 #2733, D4 #2745.
  All `WIP`, `state: open`.
- **New since round 6**: PRs #2731 (D2), #2735 (B3), and #2736 (B6) have entered GitHub's
  merge queue (`gh-readonly-queue/develop/pr-*` branches visible via `git branch -r`).
  These are actively being processed for merge but have not yet landed on develop.
- Tree survey at this head: `referral|payout|reward_eligib|self_referr|chargeback|full_month|trial_entitle|paid_activation|qualifying_payment`
  -> **0 hits** in `packages/*/src` + `packages/hive-conductor/backend`.
  `alembic/versions/` (81 files) -> **0** for `referral|trial|reward|payout`.

### New artifact: `packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`

An architecture fitness function that scans every `.py` file under `packages/*/src` and
`packages/hive-conductor/backend` for terms indicating the B1-B7 production surface has
landed. Two tests:

- `test_m7_certification_surface_exists` (xfail strict=True) -- scans for referral attribution,
  full-month qualification, settlement, tenant opt-out policy, trial entitlements in production
  code; migrations for referral/trial; and D1-D4 decision records in `docs/adr/`. Currently
  reports 9 missing surfaces (4 production surfaces + 1 migration + 4 ADRs). Marked as xfail
  so it documents BLOCKED without breaking CI; will raise XPASS once dependencies merge.
- `test_certification_readiness_detector_is_not_vacuous` -- self-proof verifying the scanner
  finds known-merged terms (`coin_ledger`, `registration_policy`); PASSES today.

Deliberately separate from round 6's graph-runtime purity test (which asserts an *absence*)
because readiness asserts a *presence*. Different direction, different failure mode.

### Validation outcomes (run locally at this head, not inherited)

| Command | Outcome |
| --- | --- |
| `uv run ruff check .` | **All checks passed!** |
| `uv run ruff format --check .` | **7772 files already formatted** (+2: the test and its inventory note) |
| `PYTHONPATH=packages/maistro-core/src uv run pytest packages/maistro-core/tests/fitness -v --timeout=30` (CI's exact step) | **50 passed, 1 xfailed** (47 before round 6 + 2 from round 6 + 2 from round 7, with 1 xfail from the readiness gate) |
| `uv run python scripts/check-suite-inventory.py --update --suite packages/maistro-core/tests --note m7-certification-readiness` | recorded `packages/maistro-core/tests: +2` |
| `uv run python scripts/check-suite-inventory.py` | **ok: 21 suite(s) match**; 39,763 unique identities (= round 6's 39,761 + 2), 0 duplicates |
| `uv run python scripts/check-test-duplicates.py` | **ok: no byte-identical test files** |
| `git diff --check` | PASS |

No production file, migration, route, quality ledger, grant or `inventory/baseline.json` was
changed. Inventory note: `docs/testing/inventory-notes/m7-certification-readiness.md`.

### AC-by-AC at `0584b9fce8` + this round

| Acceptance criterion | Status |
| --- | --- |
| Production E2E proves no reward before full paid month | **UNVERIFIED** -- no qualification or payout path merged (B6 #2736 in merge queue, B7 #2728 open). |
| No duplicates under concurrent or replayed events | **UNVERIFIED** -- no settlement idempotency surface merged (B5 #2732, B7 #2728 open). |
| Self-referral, refunds, chargebacks and early cancellation tested | **UNVERIFIED** -- no attribution/reversal path merged; D2/D3 economics unratified. |
| Tenant opt-out respected | **UNVERIFIED** -- B4 #2748 open (WIP), not merged. |
| Record exact evidence and economics; no graph-runtime commercial dependency | **Structural clause: EXECUTED, GREEN** (round 6 fitness function). **Readiness clause: EXECUTED, XFAIL** (round 7 readiness gate). **Economics clause: UNVERIFIED** -- D2 #2731 in merge queue, D4 #2745 open; no realized referral cost or reward unit exists to record. |

Verdict remains **BLOCKED** on AC1-AC4 and AC5's economics clause: the certification target
(merged B1-B7 path + ratified D1-D4) still does not exist. This round's contribution is the
second independently-solvable B8 artifact: an executable readiness gate that will automatically
pass once the dependencies merge (XPASS), signaling that the xfail marker should be removed
and the full certification test plan executed. The unblock contract from round 2 stands; its
step "structural assertion over the shipped tree" is now two fitness functions (round 6 purity
+ round 7 readiness), and the rest requires the B1-B7 ladder to land first.
