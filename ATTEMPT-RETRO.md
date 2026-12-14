# Attempt retrospective — #2864 CI-repair round 2 (L2864): develop sync + exact-debt-ledger evidence

## What I tried
- Salvaged the inherited mid-merge state (MERGE_HEAD fb5ff64db2 = develop's #2839
  fusion commit; sole conflict: ATTEMPT-RETRO.md, per-lane scratch): backed up
  both patches (`../incoming-2864-midmerge-fb5ff64d{,staged}.patch`), resolved
  the scratch conflict as L2864-primary + labeled appendix, committed the merge
  as dac097492f. Then merged origin/develop c8580af36f (#2880 + #2878) as
  cb46d8826c — merge-base with origin/develop is now exactly the brief's base.
  No reset/clean/restore anywhere.
- Audited the auto-merged `quality/vulture-baseline.json` against the documented
  row-loss hazard: staged multiset = 1196 + 54 + 12 − 2 − 1 = 1258 (the −1 is
  theirs' legitimate `schemas.py::overall` prune; the fusion nodes now consume
  `AgentSpec.overall`, so the finding is genuinely gone from the tree scan).
- Ran the exact-debt-ledger gate with CI's exact argv and RATCHET_BASE_REV=origin/develop;
  ran `--update` to test candidate-ledger exactness; ran the full battery
  (ruff, format, commerce 88, ext-harness 273, suite inventory 22, mypy CI argv,
  reachability).
- Fixed one real defect found by re-verifying prior findings first-hand:
  `packages/commerce/README.md` usage example imported a non-existent `Order`
  (real type is `OrderRecord`, types.py:332) — ImportError probe before, valid
  import after. Committed.

## What worked
- Both merges completed cleanly; `git status` clean after each commit.
- `--update` on the vulture gate produced **zero diff**: the candidate ledger is
  provably exact at the synced head (1258 scan findings = 1258 ledger rows, 0
  unclassified, 0 never_allowlist). There is nothing unbanked to amend and
  nothing eliminated to prune — the ledger-amendment instruction has no
  remaining work.
- All deterministic checks green at cb46d8826c: ruff check/format, commerce
  88 passed, ext-harness 273 passed, full-tree suite inventory ok (22 suites),
  `mypy --strict packages/maistro-core/src` clean (after `uv sync --locked
  --all-extras`; the one import-not-found for `maistro_bootstrap.cli` was a
  missing-extra env artifact — file untouched since initial release), plain
  check-reachability exit 0.
- Quality ledgers vs origin/develop show only additive commerce rows (radon
  +20, reachability +16, dispositions +24, lifecycles +4, vulture +75/−3); no
  silent row loss.

## What didn't
- The exact-debt-ledger gate still exits 1 **by design**: 66 commerce
  identities (54 `protocol-and-adapter-port` + 12 `pydantic-declarative-field`,
  all reviewed-retained API surface asserted in tests) are NEW against the
  trusted base and `ratchet_provenance.load_authorizations` reads
  `quality/ratchet-authorizations.json` **at the base SHA** — verified in
  scripts/ratchet_provenance.py:600-640. No branch-side edit can authorize them;
  a branch-side grant is inert. The radon (2 keys), reachability (16 modules)
  and execution-lifecycles (`commerce.types::OrderStatus`) trusted halves have
  the same structure.
- Issue DoD "reaches a sandbox fulfillment order from the shell" remains open:
  no `[project.scripts]` in packages/commerce/pyproject.toml and zero commerce
  references in hive-conductor/maistro-server sources (re-verified this round).

## What might work next
- Land ONE grant commit on develop amending `quality/ratchet-authorizations.json`
  — `vulture` += the 66 `path::message` rows (already banked exactly in this
  branch's ledger), `radon` += `submit_order@11`/`preflight_cover@13`,
  `reachability` += the 16 commerce module identities, `execution-lifecycles`
  += `commerce.types::OrderStatus`, each with owner/issue/reason — then merge
  this branch; every trusted-base gate goes green with zero tree changes.
- Then close the DoD consumer slice: wire commerce into hive-conductor
  (widget registration + server-side action reauthorization) and add the shell
  path (finalized BookMaker artifact → preflight → sandbox fulfillment order).
- Retry the pip-audit CI jobs; documented registry-outage flakes.
