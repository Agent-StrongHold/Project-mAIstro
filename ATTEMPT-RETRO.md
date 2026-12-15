# ATTEMPT-RETRO — #2888 slice 1 lane (auto-2888-2888-lightning-node-decision-1, verification round 4 @ 62a51400bb)

## What I tried
- Deep verification of the prior MERGE-READY (job b4ceb4fa was fast-path: 3 deterministic checks,
  LLM review skipped — its claim was not trusted). Re-ran the full gate battery with CI's exact
  argv at this head: ruff check + format, check-citation-status-provenance, check-adr-index,
  generate-spec-ac-defined-index + `git diff --exit-code docs/specs/README.md` (clean),
  check-adr-status-language, check-doc-links, check-backlog-consistency, check-reachability,
  check-suite-inventory (21 suites), check-vulture-baseline CI argv (1195→1195),
  check-stale-baselines (3 artifacts), capture-baseline-provenance --mode verify (3 artifacts),
  check-ratchet-provenance (60 consumers). All exit 0.
- Reproduced the one failing CI gate at CI's exact recipe (quality.yml:2927): fresh env with
  `uv pip install -e packages/maistro-evolve pytest-timeout`, leftover PG container
  maistro-2888-s2-pg (port 55501, maistro_test at alembic head 076), `RATCHET_BASE_REV=origin/develop`,
  `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 330ca84812cf0ec04d6b28044772de45d4030ffd`
  → `FAIL: the repository moved away from its recorded state` / `design_coverage: 45.8899 falls
  below the floor of 46.1598` over 171 taken decisions (base fold had 170); mandate halves all
  pass (criteria 0/0, chain 0, decisions 0). FAIL→exit 1 code-confirmed
  (scripts/check_ac_state_impl.py:1541,2523-2526).
- Verified slice-1 ACs first-hand. AC-1: ADR-027 front matter Accepted/accepted:2026-12-14 +
  history entry; ADR-INDEX row 45; SPEC-018 Accepted (check-adr-index gate green). AC-2: the five
  decisions each carry reasons and deconfliction — cross-refs re-checked in-tree: ADR-023
  "LDK embedded or sidecar / $50 hot cap / admin-cold signature / auto-receive"
  (ADR-023-agent-crypto-ops.md:87-90), ADR-021 hierarchy m/44'/9000'/0' (:60-65), 9001 taken by
  SPEC-070626-5341-local-ca-from-seed.md:87, ADR-025 Deferred, ADR-074 Accepted. AC-3:
  `git diff --numstat origin/develop HEAD -- quality/` empty; diff is docs-only (4 files).
- Code-verified in-branch unfixability: ac_state_notes.py fold() takes max over BASE notes for
  the floored design_coverage; bounds() folds notes at the base revision;
  authorized_floors(bound.base_sha) reads quality/ratchet-authorizations.json at the base
  (check_ac_state_impl.py:1775-1810) — a candidate note (--bank) or candidate grant cannot move
  the regression floor (check_ac_state_impl.py:2500-2526). 9002 unclaimed in
  _crypto.py `_SECP256K1_COIN_TYPES = {"0'", "60'"}` (:34).

## What worked
- 13/14 gates green at this head with CI's exact argv (list above). Vulture ledger needs no
  amendment (1195→1195, exit 0) and was not touched. No inventory delta: docs-only change, zero
  test changes, suite inventory 21/21.
- The failure reproduction matches CI run 49473182186 (job 152298341171) verbatim; the second
  failed job ("Quality gate (Pillars 1–4, 7, 8)") is only its dependent. Single root cause.

## What didn't
- The design_coverage gate cannot pass in-branch — now proven from code, not just prior retros:
  the floor folds max over the 59 base notes at 330ca84812cf, grants are read at the base, the
  branch's only legitimate moves (banking, proving criteria) are respectively invisible to the
  base fold or out of slice-1 scope ("No product code changes in the slice; ratchet gates
  untouched", docs/planning/epic-2888-slices.md slice 1 AC-3). Keeping ADR-027 Deferred would
  fix the metric but contradict slice-1 AC-1 and the issue mandate.

## What might work next
- SUPERVISOR (two-merge rule, precedented verbatim by `6c739f054f`/#2145 and `e8793477ec`/#1853,
  both found in this repo's history): land a grant-only PR to develop
  `chore(quality): authorize design_coverage fall to measured 45.8899 (two-merge rule)` adding
  the first entry under "ac-state" in quality/ratchet-authorizations.json:
  `design_coverage@45.8899` (owner @BlakeMatthews-dev, issue #2888, reason: ADR-027
  Deferred→Accepted per owner decision 2026-12-14 adds one zero-reachable-criterion taken
  decision; denominator 170→171; 46.1598×170/171=45.8899). Then re-evaluate this branch
  unchanged — the gate passes with zero branch changes.
- Slice 2 (`lightning-seed-derivation-path`): `lightning_node m/44'/9002'/0'` +
  `lightning_hot m/44'/9002'/1'` into `_PATHS`, `"9002'"` into `_SECP256K1_COIN_TYPES`
  (packages/maistro-core/src/maistro/identity/_crypto.py:34,50).

## Historical appendices (full texts durable in git history)
- Round 3 (`62a51400bb`) develop-tip merge salvage + named-gate reproduction; round 2
  (`dc286636e1`) and round 1 (`1780825e49`): merge salvage + first diagnosis. L2884 round 2:
  `330ca84812`. L2889: `09ad85d61e`. L2886: `0d811a2355`.
