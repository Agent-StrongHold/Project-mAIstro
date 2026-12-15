# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1, repair round 3 @ 338199d43c)

## What I tried
- Salvaged the inherited mid-merge state: the prior attempt died inside `git merge 330ca84812`
  (develop tip, #2898 stale-baseline gate); sole conflict was ATTEMPT-RETRO.md. Resolved per
  house pattern (this lane primary; L2884 retro durable at `330ca84812`) → merge commit
  `338199d43c`; branch 0 commits behind develop; `git diff --numstat 330ca84812 HEAD -- quality/`
  empty; branch delta vs develop tip is docs-only (ADR-027, SPEC-018, ADR-INDEX, this file).
- Re-verified all three slice-1 ACs first-hand at the merged head. AC-1: ADR-027 front matter
  `status: Accepted` / `accepted: 2026-12-14` + dated history entry
  (`docs/adr/ADR-027-lightning-federation.md:6,14-34`); SPEC-018 Accepted (`docs/specs/SPEC-018-lightning-federation.md:6`); ADR-INDEX row 45 Accepted 2026-12-14. AC-2: "Node-infra
  decision (2026-12-14)" (`ADR-027-lightning-federation.md:95-163`) names all 5 decisions (LND
  opt-in sidecar / embedded Neutrino BIP-157/158 / `m/44'/9002'/{0,1}'` secp256k1 / signet
  default / $50 hot cap + admin-cold-signature + keysend budgets), each with reasons and explicit
  ADR-021/023/025/074 deconfliction; cross-refs spot-checked in the cited files (ADR-023:87-90,
  ADR-025:54, ADR-021:65-66, SPEC-070626-5341:87 `_CA_PATH m/44'/9001'/0'`, `_crypto.py:34`).
  AC-3: docs-only diff, ratchet ledgers untouched.
- Battery at `338199d43c`: ruff check + format, check-adr-index, adr-status-language,
  citation-status, doc-links, backlog-consistency, check-suite-inventory (21 suites match),
  check-stale-baselines `--inventory quality/stale-baseline-inventory.json` (ok: 3 artifacts),
  capture-baseline-provenance `--mode verify` (3 artifacts re-derive), check-reachability (exit 0),
  check-vulture-baseline with CI argv (1195→1195, exit 0), check-ratchet-provenance (60 consumers,
  exit 0), `pytest tests/test_capture_baseline_provenance.py tests/test_check_stale_baselines.py`
  (56 passed).
- Reproduced the named CI failure with CI's exact recipe: fresh `maistro_test` DB in container
  maistro-2888-s2-pg (port 55501), `uv sync --locked --all-extras`, `uv pip install -e
  packages/maistro-evolve pytest-timeout`, age present, `alembic upgrade head` → 076, then
  `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 09ad85d61ee...` with
  MAISTRO_TEST_PG_DSN/DATABASE_URL and `RATCHET_BASE_REV=origin/develop`.

## What worked
- Every gate except one is green at the merged head (list above). The acceptance mandate halves
  all pass: criteria added/newly claimed 0, unproven 0 ("OK: every criterion this change declares
  is proven"), chain 0 absent links, decisions 0; "passing rung measured: yes"; "ticked but
  unproven: 0".
- Failure mechanism re-verified verbatim, not trusted from prior retros: `FAIL: the repository
  moved away from its recorded state` / `design_coverage: 45.8899 falls below the floor of
  46.1598`; bound folded from 59 notes at `330ca84812cf` (the merge base); floor note =
  `auto-2315-2315-wire-security-unenforced-controls-onto-the.json:8`; arithmetic
  46.1598×170/171=45.8899 (ADR-027 Deferred→Accepted adds one zero-criterion taken decision).

## What didn't
- The one failing gate is mechanically unfixable in-branch: `scripts/ac_state_notes.py:198`
  fold() takes `max` over BASE notes for coverage floors and `scripts/ratchet_provenance.py:12`
  reads ledgers as of the merge base, so no candidate note/grant/`--bank` edit can move the floor
  (candidate notes are not in the base fold; `quality/ratchet-authorizations.json` "ac-state" key
  is empty at base). Same conclusion as rounds 1–2, now re-proven first-hand at the develop-tip
  merge base.

## What might work next
- SUPERVISOR (two-merge rule, precedented by `6c739f054f`/#2145 and `e8793477ec`/#1853): land a
  grant-only PR to develop `chore(quality): authorize design_coverage fall to measured 45.8899
  (two-merge rule)` adding the first entry under "ac-state" in
  `quality/ratchet-authorizations.json`: `"design_coverage@45.8899":
  {"owner":"@BlakeMatthews-dev","issue":"#2888","reason":"ADR-027 Deferred→Accepted (owner
  decision 2026-12-14) adds one taken decision whose SPEC-018 criteria are unexecuted; denominator
  170→171; slice 1 is docs-only by its own AC"}`. Then re-evaluate this branch unchanged — the
  gate passes with zero branch changes.
- Slice 2 (`lightning-seed-derivation-path`): add `lightning_node m/44'/9002'/0'` +
  `lightning_hot m/44'/9002'/1'` to `_PATHS` and `"9002'"` to `_SECP256K1_COIN_TYPES` in
  `packages/maistro-core/src/maistro/identity/_crypto.py` (9002 verified unclaimed, 9001 taken).
- Container maistro-2888-s2-pg (port 55501, maistro_test migrated to 076) left running.

## Historical appendices (full texts durable in git history)
- Round 2 (`dc286636e1`) and round 1 (`1780825e49`): this lane's prior salvage + first
  named-gate reproduction. L2884 round 2: `330ca84812`. L2889: `09ad85d61e`. L2886: `0d811a2355`.
