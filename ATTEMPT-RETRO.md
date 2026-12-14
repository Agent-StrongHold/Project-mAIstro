# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), verification+develop-sync round at head b1c6c3361a

## What I tried
- Resolved the named previous block's develop-sync half: fetched origin; develop advanced one commit to `09ad85d61e` (#2895 slice plan, docs-only) → merged into the branch; the single `ATTEMPT-RETRO.md` conflict resolved lane-primary with the develop round appended as a labeled appendix → merge commit `b1c6c3361a`; `git diff --numstat origin/develop -- quality/` = empty (no ledger drift).
- Verified the grant did NOT land: `09ad85d61e` touches only ATTEMPT-RETRO.md + docs/planning/epic-2889-slices.{md,json}; its `quality/ratchet-authorizations.json` has 0 marketplace entries.
- Re-ran the battery from scratch at `b1c6c3361a` (base `09ad85d61e`): ruff check/format clean (8027 files); `pytest packages/maistro-core/tests` → **19679 passed / 1443 skipped / 9 xfailed / 0 failed** (786s); mypy packages/maistro-core/src → 929 files clean; check-suite-inventory 21 suites OK; enumerations-provenance, check_enumerations, promotion-surface, shipped-surface-truth --require-clean, doc-links, contract-markers, test-duplicates, merge-markers, credential-authority, radon (124→124), cross-package-imports all exit 0.
- CI-exact blocking gates re-run: `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 1 "New Vulture debt is not authorized by the trusted base … land a reviewed grant first"; `check-reachability-provenance.py` → exit 1: 3 NEW unreachable modules (maistro.marketplace{,.models,.service}) "absent from trusted base and not previously authorized"; `check-ratchet-provenance.py` aggregator exit 1 on the reachability sub-gate.
- Re-verified all four ACs against production code (not just tests): cap gate `service.py:355-357` resolves ONLY via CapabilityResolver before any lock; `_release` re-checks Phantom fail-closed with adapter-read balances; `_reject`/`dispute_delivery` refund+strike; `get_bench_score` recorded-wins-then-resolver. No tree edits (verifier round).

## What worked
- Full core suite green at the merged head (19679 passed, 786s); marketplace 36 + commercial-boundary 5 = 41 targeted tests pass; inventory note (+36) matches the collected count exactly.
- All four issue ACs proven by meaningful executed tests: AC1 `test_release_credits_maistro_and_owner_balances` (gross=10000/inbound=0/adapter-reported balances/HTLC consumed/bench 42.5), AC2 1e9-sat refusal + no-lock + owner-delegation + structural signature guard + DenyAll default, AC3 refund+strike (customer-only, state-guarded), AC4 `test_bench_score_resolvable_from_lightning_key` (unknown→None, recorded wins).
- Merge resolution preserved every lane's retro (full texts in git history at `2f492b3383` / `09ad85d61e`).

## What didn't
- The driver's promised `check-*.log` files are absent from the job directory (only dispatch-context.json/events.jsonl/manifest.json/state.json) — every check was re-run locally instead.
- The two grant-dependent gates remain red — fresh evidence confirms the grant has still not landed on develop (0 marketplace entries in `09ad85d61e`'s ratchet-authorizations.json), so the two-merge rule keeps them red regardless of any in-branch edit; not repairable in-lane.

## What might work next
- Land the grant PR on develop FIRST: quality/vulture-baseline.json +46 rows (24 pydantic-declarative-field, 6 dataclass-declarative-field, 14 core-public-api-surface, 2 protocol-and-adapter-port); quality/ratchet-authorizations.json vulture+reachability entries; quality/reachability-dispositions.json LIBRARY group for maistro.marketplace{,.models,.service} (pattern: events-envelope-library). Then this branch's gates go green with zero code change — verify with the same CI-exact commands.
- After the grant: #2890 BIP-322 delegation wires into CapabilityResolver (seam already takes (maistro key, owner user id)); #2891's settle ledger adopts `settle_to_user`.
