# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1, salvage round 2 @ 67ba2f44bb)

## What I tried
- Salvaged the inherited mid-merge state: a prior attempt had started `git merge origin/develop`
  (09ad85d61e, the #2889 wallet-economy slice plan). Two planning docs auto-staged; sole conflict
  was ATTEMPT-RETRO.md (both sides' retros already committed). Resolved per house pattern (each
  lane overwrites the scratch file; the #2889 retro is durable at 09ad85d61e) and committed the
  sync as `67ba2f44bb` — branch now 0 commits behind develop; quality/ ledger drift 0 rows.
- This job's manifest has `checks: []` and no check-*.log files, so I ran the battery myself at
  the merged head: ruff check/format, check-adr-index, adr-status-language, citation-status,
  backlog-consistency, doc-links, check-ratchet-provenance (base 0d811a2355eb → candidate
  67ba2f44bbad, all ledgers 0→0), vulture with CI's exact args (1195→1195, exit 0),
  check-suite-inventory (21 suites match).
- Reproduced the named CI failure with CI's exact recipe: dedicated pgvector/pg18 container
  (maistro-2888-s2-pg, port 55501), `uv sync --locked --all-extras`, `uv pip install -e
  packages/maistro-evolve pytest-timeout`, age present, `alembic upgrade head` → 076, then
  `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 09ad85d61ee...`
  with CI's DSN env and `RATCHET_BASE_REV=origin/develop`.

## What worked
- Slice-1 deliverables verified first-hand at the merged head: ADR-027 front matter
  `status: Accepted` / `accepted: 2026-12-14` + dated history entry (lines 6, 32-34);
  ADR-INDEX.md row 45 Accepted 2026-12-14; SPEC-018 status Accepted. Decision body names LND
  sidecar (line 106), embedded Neutrino BIP-157/158 (line 122), `m/44'/9002'/0'` +
  `lightning_hot m/44'/9002'/1'` (line 134), signet default (line 146). All doc gates green.
- AC-test half of the gate passes: ac-state.json `measured: True`; criteria/chain/decision
  mandates all OK ("OK: every criterion this change declares is proven"); 0 ticked-but-unproven.
- Failure mechanism re-verified first-hand, not trusted from the prior retro: ac_state_notes.py
  fold() docstring "`min` for debt and `max` for coverage" (floors fold by max over base notes);
  ratchet_provenance.py:12 "read the ledger as of the merge base"; arithmetic exact
  46.1598×170/171=45.8899 (ADR-027 Deferred→Accepted adds taken decision #171).
- Grant precedents confirmed: 6c739f054f (#2145) and e8793477ec (#1853) are grant-only
  design_coverage authorizations landed on develop; `quality/ratchet-authorizations.json`
  already has an empty "ac-state" key awaiting the first entry.

## What didn't
- The gate cannot pass in-branch: the bound folds from 59 notes at base 09ad85d61ee5 and grants
  are read at the merge base, so no note/bank/grant edit on this branch lowers the floor
  (--bank here is a no-op; a banked candidate note folds under the base max). Verbatim local
  error: `FAIL: the repository moved away from its recorded state` /
  `design_coverage: 45.8899 falls below the floor of 46.1598`.

## What might work next
- SUPERVISOR (two-merge rule, precedented): land grant-only PR to develop
  `chore(quality): authorize design_coverage fall to measured 45.8899 (two-merge rule)` adding
  the first entry under "ac-state" in `quality/ratchet-authorizations.json`:
  `"design_coverage@45.8899": {"owner":"@BlakeMatthews-dev","issue":"#2888","reason":"ADR-027
  Deferred→Accepted (owner decision 2026-12-14) adds one taken decision whose SPEC-018 criteria
  are unexecuted; denominator 170→171; slice 1 is docs-only by its own AC"}`. Then re-evaluate
  this branch unchanged — the gate passes with zero branch changes.
- Slice 2 (`lightning-seed-derivation-path`): add `lightning_node m/44'/9002'/0'` +
  `lightning_hot m/44'/9002'/1'` to `_PATHS` and `"9002'"` to `_SECP256K1_COIN_TYPES` in
  `packages/maistro-core/src/maistro/identity/_crypto.py` (9002 verified unclaimed, 9001 taken).
- Container maistro-2888-s2-pg (port 55501, db maistro_test, migrated to 076) left running.


## Historical appendix (L2884 lane, full text durable in git history at `330ca84812`)
- **#2884 implement round 2** (stale-baseline gate): root-caused CI failures to `check-stale-baselines.py` built-but-never-wired → reachability cascade; implemented `scripts/capture-baseline-provenance.py` + `quality/stale-baseline-inventory.json` (frontier-pinned derivation provenance), wired into `Quality / Reachability`, 37 new tests + inventory notes; full battery green at `2fd7ea7b42` per its retro.
