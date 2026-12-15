# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), verification+sync round at head 05c15d56e8

## What I tried
- Snapshot: this round processed only issue #2892 on branch auto-2892-… at 05c15d56e8; job dir contained **no `check-*.log` files** (4th consecutive round) — every gate re-run locally with CI's exact argv (grep from `.github/workflows/{quality,vulture-ratchet,ci}.yml`), and the logs were written INTO the job dir by this run so the next round does not reconstruct from scratch.
- Read dispatch-context.json issue body verbatim: AC1 list→accept-under-cap→escrow→attested release→both balances; AC2 cap-excluded work unacceptable whatever the price; AC3 rejected delivery refunds escrow + strike; AC4 bench score resolvable from the Lightning key.
- Pre-merge battery at 05c15d56e8 (all logged to the job dir): pytest marketplace+skills-marketplace+import-pipeline+design-loop = **134 passed**; `ruff check .` + `ruff format --check .` clean (8027 files); `check-ratchet-provenance.py` OK (56 consumers, 0 lifecycle violations); `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` **exit 1** — 1195 reviewed → 1241 findings, 46 new identities in gate-verbatim categories (24 pydantic-declarative-field, 6 dataclass-declarative-field, 14 core-public-api-surface, 2 protocol-and-adapter-port), identical to the evidence corrected in commit 05c15d56e8.
- `git fetch origin`: origin/develop **moved 09ad85d61e → 330ca84812** (#2898 stale-baseline gate from #2884). Verified `origin/develop:quality/ratchet-authorizations.json` and `vulture-baseline.json` contain **no grant for the 46 marketplace identities** (only the old `skills/marketplace.py::uninstall` row matches "marketplace") — the two-merge prerequisite is still outstanding.
- Merged origin/develop into auto-2892 per lane brief; sole conflict ATTEMPT-RETRO.md resolved with this file (no code conflict; marketplace package, `scripts/check-reachability.py` and `verify-wheel-imports.py` touches do not overlap #2898's files). Post-merge gates re-run below.

## What worked
- Marketplace suite green at this head: 36 marketplace tests + 98 adjacent (skills marketplace/import pipeline/design-loop proof) — the AC1–AC4 library-seam evidence holds (AC1 `test_release_credits_maistro_and_owner_balances` test_marketplace.py:381 drives the production service and asserts adapter-reported balances vs independently captured `*_before`; AC2 :282/:292 bounty stays OPEN, zero HTLC locks, refusal at price 1e9; AC4 :596 unknown keys return None).
- Develop sync was clean except the retro; develop's additive inventory deltas (+37, #2884) absorb into the sum without regeneration.
- The vulture failure signature is byte-identical across four rounds — evidence is stable, not drift.

## What didn't
- `check-vulture-baseline.py` exit 1: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." Not repairable in-tree (ledger/grant edits prohibited in ordinary implementation lanes; this is not an exact-debt-ledger CI-repair round). Develop's new #2898 commit does not carry the grant either.
- Production end-to-end for AC1–AC4 remains unprovable in-repo: ADR-120826-2711 keeps money/verification adapters with the one commercial ledger outside this repo; epic #2889 dependencies (#2888 Lightning node, #2890 BIP-322 delegation, #2891 settle ledger) are unimplemented.

## What might work next
- Land the reviewed 46-row grant on develop first (categories verbatim above; rows regenerate via the CI-exact command `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`), then re-run the vulture gate on this branch — it should pass with no branch-side ledger edit.
- Owner/reviewer disposition on the library-first boundary (contract leaves until #2888/#2890/#2891 + the commercial composition land); when the first runtime consumer exists, prune the three reachability classification entries (#41/#1852 precedent).
- Driver: `check-*.log` files now exist in the job directory written by this run — keep emitting them each round.
