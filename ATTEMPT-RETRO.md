# ATTEMPT-RETRO — #2889 slice 2 (`subagent-wallet-spawn`), lane L2889

## What I tried
- Salvaged the prior attempt's uncommitted work first: `git diff > ../incoming-2889.patch` (305 lines), then validated it instead of restarting. No resets/cleans used; pre-existing stashes untouched.
- Read issue #2889 + 47 comments from dispatch-context.json; confirmed the committed decomposition (`docs/planning/epic-2889-slices.json`, HEAD `09ad85d61e`) and that slice 1 (wallet-balance-model, `maistro.types.wallet` + `PrincipalWallet`) landed at HEAD `2d35c37280` (#2905).
- Inspected the diff: new `maistro/agents/wallet_spawn.py` (allocate_spawn_wallet, scope_agent_coin_ledger, lightning path/fingerprint), `SpawnWalletAllocation` wire mirror on `AgentSpec`, spawner funnel allocation before any model call, factory scoping, scoped-view billing guard in `base.py`, 17 tests, inventory note, baseline regenerations (reachability 1629→1630, stale sha, one vulture row pruned because `ErrorType.DEPENDENCY_FAILED` is now used).
- Full validation battery: ruff check/format, 17 new + 1000 agents + 55 conformance/spawner tests, capture-baseline-provenance --mode verify, check-stale-baselines, check-reachability, check-vulture-baseline, check-ratchet-provenance, check-promotion-surface(+provenance), check-shipped-surface-truth --require-clean, check-suite-inventory, check-adr-index, check-citation-status, check-backlog-consistency, check_direct_effects/check-model-egress/check-design-model-egress, check-radon-baseline, mypy on the 7 changed modules.
- Committed everything including this retro; re-ran ratchet gates post-commit.

## What worked
- The salvaged slice-2 implementation is sound: 17/17 new tests pass, 1000/1000 agents tests pass, and every CI-equivalent quality gate exits 0 with CI's exact arguments (e.g. `capture-baseline-provenance.py --mode verify` → "reproduce their derivations and provenance"; `check-suite-inventory.py` → "ok: 21 suite(s) match"; radon/vulture/ratchet-provenance → "OK: no candidate-approved expansion").
- The inventory note's `+17` delta already reconciles the suite gate (expected = counts + Σ note deltas; `--update` produces no diff).
- The vulture row prune is mandatory, not a ledger edit: the scan no longer reports `agent_spec.py::DEPENDENCY_FAILED` (the funnel's refusal path uses it), and the baseline must match the scan.

## What didn't
- `scripts/check-model-egress.py` first exited 1 — that was `grep -i "direct-effect"` failing on the underscore name `check_direct_effects.py`; both scripts pass (49 call sites, all dispositioned). No gate actually failed.
- `check-vulture-baseline.py` with NO arguments exits 1 post-commit: its default scan covers `packages/hive-conductor/backend/tests` and `packages/maistro-design/tests` rows the blocking job never scans (the documented AGENTS.md trap). With CI's exact arguments — `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — it exits 0 ("1195 reviewed identities -> 1194 findings", the pruned row).
- Several first-pass results were piped (`cmd | tail; echo $?`), which reports `tail`'s status. Re-ran every gate with true exit capture (`cmd >/dev/null 2>&1; echo $?`): reachability, promotion-surface(+provenance), suite-inventory, stale-baselines, shipped-surface-truth, ruff check/format, all test suites — all genuinely 0.
- mypy flags `cli/_install.py` import-not-found for `maistro_bootstrap.cli` — pre-existing venv gap (file untouched by this diff; zero diff hits), not a regression.
- No driver `check-*.log` files exist in the job directory; I ran all deterministic checks myself.

## What might work next
- Slice 3 (`admission-balance-gate`, P0): name the principal at the charge seam — replace the interim `RuntimeError` in `Agent._record_outcome` (base.py:1256) with a principal-named charge, then wire zero-balance admission refusal before Run admission (issue AC-2). The funnel's per-spec `wallet_allocation` and the factory's scoped view are the two seams to consume.
- Slice 4 (`revocation-cascade`): revoke a principal → cascade cap_ref prefix + Lightning-path descendants (AC-3). `is_derived_cap_ref` and `derive_child_lightning_key_path` are the containment primitives, already tested.
- Slice 5 (`settlement-reconciliation`): settle ledger vs Lightning node payments (AC-4).
- Keep `AgentSpec.wallet_allocation` as the wire mirror (`SpawnWalletAllocation`); do NOT import `maistro.types.wallet` into `agent_spec.py` — the promotion-surface gate forbids it and the conversion at `wallet_spawn._grant_of` is the designed boundary.
- Always run vulture/ratchet gates with CI's exact arguments and true exit capture — never `cmd | tail; echo $?`.
