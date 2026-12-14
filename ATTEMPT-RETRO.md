# Attempt retrospective — #2864 CI-repair round (L2864, exact-debt-ledger focus)

## What I tried
- Salvaged the inherited mid-merge state (MERGE_HEAD 48254f8d248fa = the develop
  base named by the lane brief; sole conflict: ATTEMPT-RETRO.md, per-lane
  scratch): backed the conflict up to `../incoming-2864-midmerge-backup.patch`,
  resolved as a combined document, committed the merge as c7d3d2b1ab. No
  reset/clean/restore anywhere.
- Re-ran the vulture gate with CI's exact argv
  (`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`) at the merged head: scan 1259 findings,
  candidate ledger 1259 rows, 0 unclassified, 0 never_allowlist, NO candidate
  deltas — the candidate half is exact. The exit 1 is solely the
  trusted-authorization half: 66 NEW identities (12 `pydantic-declarative-field`
  + 54 `protocol-and-adapter-port`) not authorized at base 48254f8d24.
- Reproduced and FIXED the GitHub `test` job failure
  (`test_certification.py::TestPolicySync::test_embedded_roots_equal_the_repository_namespace_policy`,
  "Extra items in the left set: 'commerce'"): c43074d3e5 added `commerce` to
  `extensions/namespace-policy.json` but not to the embedded
  `PRODUCT_PRIVATE_ROOTS` in `packages/maistro-ext-harness/src/maistro_ext_harness/security.py`.
  One-line sync fix, committed as 297d24b51b.
- Ran the whole failing-gate sweep with CI semantics (RATCHET_BASE_REV=origin/develop):
  radon, reachability, reachability-dispositions-provenance,
  reachability-provenance, execution-lifecycles, check-ratchet-provenance,
  shipped-surface-truth, promotion-surface, dependency-namespaces,
  security-inventory, convergence-matrix.

## What worked
- The merge completed cleanly; the tree ends clean at 297d24b51b.
- Post-fix: ext-harness suite 89 passed (was 88 passed + 1 failed); the
  coverage (registry + extension suites) producer's three legs pass under
  coverage locally (registry 366, ext-harness 273, ext-sdk 147; my added line
  in security.py is covered, the one missed line 258 is pre-existing).
- All candidate-ledger halves are green at the merged head: vulture 1259=1259
  exact; radon 126 banked at measured complexity (submit_order@11,
  preflight_cover@13); plain `check-reachability.py` exit 0 (91 unreachable, all
  16 commerce modules disposed); execution-lifecycles candidate banked
  (`commerce.types::OrderStatus`); suite inventory 22 suites / 41420 unique
  identities ok; ruff check+format clean; mypy CI argv "Success: no issues
  found in 1216 source files"; commerce 88 passed; maistro-design 782 passed,
  1 skipped; hive packs pin 5 passed.

## What didn't
- The trusted-base gates still exit 1 by design — authorizations are read from
  the merge base 48254f8d24 (the two-merge rule; `ratchet_provenance
  .load_authorizations` reads `quality/ratchet-authorizations.json` at the base
  SHA): vulture 66 identities, radon 2 keys
  (`...provider.py::LuluFulfillmentProvider.submit_order@11`,
  `...preflight.py::preflight_cover@13`), reachability 16 commerce modules
  (same 16 in dispositions-provenance), execution-lifecycles
  `commerce.types::OrderStatus`. `tests/test_check_execution_lifecycles.py
  ::test_the_shipped_ledger_matches_the_shipped_code` fails for exactly this
  reason. No branch-side edit can clear these — not even a branch-side
  ratchet-authorizations.json amendment would be read.
- pip-audit jobs (security, supply chain) are CI infra flakes ("produced no
  usable report after 3 attempts ... registry/network outage; retry the job").
- The DoD consumer slice remains open: commerce is not wired into
  hive-conductor and there is no shell path from a finalized BookMaker artifact
  to a sandbox fulfillment order (issue body's DoD sentence); governed widget
  actions are declared (`required_permissions`) but no server-side reauth path
  exists while unwired.

## What might work next
- Land ONE grant commit on develop amending `quality/ratchet-authorizations.json`
  — `vulture` += the 66 `path::message` rows (exact rows already sit in this
  branch's `quality/vulture-baseline.json`), `radon` += the two
  `<key>@<complexity>` keys, `reachability` += the 16 commerce module
  identities, `execution-lifecycles` += `commerce.types::OrderStatus`, each
  with owner/issue/reason — then merge this branch: every trusted-base gate
  goes green with zero tree changes.
- Wire commerce into hive-conductor (widget registration + governed actions)
  and add the shell path for the DoD ("finalized BookMaker artifact → preflight
  → sandbox fulfillment order from the shell").
- Retry the pip-audit jobs; they are documented registry-outage flakes.

## Historical appendix — incoming round from fb5ff64db236 (L2827 fusion, round 7), preserved on develop sync
- Resolved the moved develop base first: merged `origin/develop` `48254f8d24`
  (#2869 M3-E workshop packs) into the branch; `ATTEMPT-RETRO.md` conflict
  resolved L2827-primary with the #2869 round as a labeled appendix.
- **F1–F5** fusion verifier findings fixed (by-field-name merge contract, lane
  anonymization, worktree traversal refusal, pytest count parsing, budget
  bounding); full text preserved in the L2827 lane history.
- Two gates failed on first-pass code and were fixed rather than banked: radon
  (two C(11) blocks) and vulture (ledger amendment cannot authorize
  candidate-introduced debt; base-authorized shape restored instead).
