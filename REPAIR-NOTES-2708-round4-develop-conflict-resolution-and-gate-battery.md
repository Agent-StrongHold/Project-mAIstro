# Issue #2708 — round 4 (CI repair): develop sync conflict + full gate battery

Branch `auto-2708-2708-decide-trial-duration-complimentary-credits`.
Lane-assigned starting head `1d2fa0198a`; develop base `8f3cf4fde3`.
This round's commits: merge `16e6f46f33` (conflict resolution), merge `81ea24ce53`
(fast-forward develop tip), docs commit (this note).

## What the worktree contained (salvage first)

The worktree held an **in-progress merge of `1b989adf31`** (develop's "#2711 D4
commercial-ownership record") with exactly one unmerged path: `docs/adr/ADR-INDEX.md`.
Both sides had appended an ADR row after `ADR-120326-b51e`:

- HEAD side: `ADR-120726-a70e` (this lane's #2708 trial/promotional entitlements row);
- `1b989adf31` side: `ADR-120826-2711` (develop's #2711 commercial-ownership row).

Resolution: the **union in id order** (`ADR-120726-a70e`, then `ADR-120826-2711`) —
what `scripts/check-adr-index.py` itself generates
(`OK: every ADR-INDEX row agrees with its ADR's front matter`). No other conflict existed.
Merge committed as `16e6f46f33`; the tree was clean afterwards (no other salvage,
no uncommitted wreckage from a dead job this time).

`origin/develop` had since advanced one commit (`8f3cf4fde3`, #2742 A2 Entra/Google
OIDC). `git merge-tree --write-tree` predicted a clean merge; merged as `81ea24ce53`,
**no conflicts**. The merge brought develop's own suite-inventory notes
(`docs/testing/inventory-notes/2706-*.md`) and tests with it. `git diff --numstat
origin/develop -- quality/` is empty — the quality ledgers are byte-identical to
develop's; this round edited no `quality/*.json`.

## Root cause of the RED board state

PR #2730's failing checks were `Quality / Acceptance state` and
`Quality gate (Pillars 1–4, 7, 8)`. The latter is an aggregate (`if: always()`,
`needs:` 38 leaves) whose failure line was `quality-acceptance: dependency did not
succeed` — i.e. it had no failure of its own. The single real red was
`quality-acceptance`: `scripts/check-ac-state.py --run-tests --ratchet --mandate
$MANDATE_BASE_SHA`, which at CI time (`76489a6944`) predated round 3's
`@pytest.mark.ac` bindings (`1b2ba8bc9c`). That fix was already on the branch; this
round proves it at the merged head.

## Gate battery at merged head `81ea24ce53` (CI's exact arguments)

Postgres: disposable `pgvector/pgvector:pg18` container on `127.0.0.1:5435`,
`POSTGRES_USER=maistro / POSTGRES_PASSWORD=maistro / POSTGRES_DB=maistro_test`
(same image, credentials and DSN shape as the CI service). `uv sync --locked
--all-extras`, `uv pip install -e packages/maistro-evolve`, pytest-timeout and
interrogate installed as the workflow does. `MAISTRO_TEST_PG_DSN`/`DATABASE_URL`
exported; `uv run alembic upgrade head` → head 076.

| Gate (CI job) | Command | Result |
|---|---|---|
| Quality / Acceptance state | `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 72285adaf16d230060cc051ed5dc47f997366c24` (the PR's recorded base sha) | **exit 0** — `OK: 10 debt counters sit exactly on their ceilings …`; `OK: every criterion this change declares is proven.`; `OK: this change adds no spec, decision or criterion-less document to the chain.`; `OK: this change rewrites no normative decision or contract.` |
| Quality gate (aggregate) | — | only dependency was `quality-acceptance` (green above) |
| Quality / Ruff + format | `uv run ruff check .` ; `uv run ruff format --check .` | exit 0 |
| Quality / Mypy strict | `uv run mypy --strict packages/maistro-core/src` | `Success: no issues found in 901 source files` |
| Quality / Doc links | `uv run python scripts/check-doc-links.py` | exit 0 |
| Quality / Backlog | `uv run python scripts/check-backlog-consistency.py` | exit 0 |
| Quality / Contract markers | `RATCHET_BASE_REV=origin/develop uv run python scripts/check-contract-markers.py` | exit 0 (`every contract claim is either evidenced or recorded with a reason`) |
| vulture-ratchet job | `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py` then `check-shipped-surface-truth.py` | exit 0 — every ratchet `no candidate-approved expansion` (adr-status-language, citation-status, promotion-surface, reachability, reachability-dispositions, shell-execution, contract-markers, enumerations, lifecycle) |
| Quality / Vulture ledger | `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0 — 1201 reviewed identities → 1201 findings; **no ledger amendment needed** |
| Suite inventory (C1/#286) | `uv run python scripts/check-suite-inventory.py` | exit 0 — `21 suite(s) match the recorded inventory`; develop's merged-in suites covered by its own notes |
| ADR index | `uv run python scripts/check-adr-index.py` | exit 0 after the conflict resolution |

## Targeted tests (merged head, PG DSN exported)

- `uv run pytest packages/maistro-core/tests/policy/ -q` → **50 passed**.
- `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -q`
  → **5 passed** (develop's #2711 boundary fitness, merged in this round).

## Acceptance evidence for #2708 (gate-computed, not asserted)

`quality/ac-state.json` at the merged head measures:

- `SPEC-120726-a70f`: 7/7 criteria at rung **reachable** (declared → covered →
  passing → reachable), spec tier `reachable`; module `maistro.policy.trial`;
  bound by 26 `@pytest.mark.ac("SPEC-120726-a70f/AC-*")` tests, all passing.
- `ADR-120726-a70e`: tier `reachable`, one implementing spec.

Issue criteria mapping:

1. **Record ratified policy and parameterized acceptance examples** —
   `docs/adr/ADR-120726-a70e-trial-promotional-entitlements.md` (policy decision,
   owner-configurable, no hard-coded production values — `default_trial_policy()`
   has zero production callers, verified by grep) +
   `docs/specs/SPEC-120726-a70f-trial-promotional-entitlements.md` (Gherkin
   AC-1…AC-7). Owner ratification stays explicitly pending (front matter), per the
   issue's "unresolved choices remain open" definition of done — same pattern as
   develop's sibling M7 decision ADRs (all `Proposed`).
2. **Define migration/configuration and expiry handling** — SPEC §"Migration and
   expiry handling" (expiry model, exhaustion precedence, grace semantics,
   conversion window, configuration source, migration of existing users) +
   implemented and tested semantics in `maistro.policy.trial`
   (`compute_expiry`, `compute_state`, grace-boundary AC-4 tests).
3. **Link decision to trial implementation** — SPEC front matter
   `implements: ADR-120726-a70e`; ADR/SPEC link implementation issue #2715 and
   epic #2704; the in-tree implementation is `packages/maistro-core/src/maistro/policy/trial.py`
   (414 lines) with `packages/maistro-core/tests/policy/test_trial_policy.py`
   (501 lines), reachable tier measured by the gate.

## Residual risk

- GitHub cannot be mutated from this lane: the round-4 commits (merges + this
  note) are local; the push/integration re-run of the two named gates is the
  orchestrator's step.
- `docs/adr/ADR-INDEX.md` conflict was resolved by inspection plus
  `check-adr-index.py`; the generator's own OK line is the arbiter.
