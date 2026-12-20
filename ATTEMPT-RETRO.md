# ATTEMPT-RETRO — #2891 (L2891): round 6 — all ACs + gate battery re-proven first-hand at 5351e79bf0; exact-debt-ledger terminal state re-confirmed (6th); NEW: develop advance b186f8b8f5→0857318467 conflicts with branch in 5 files

## What I tried
- Snapshot: one item — the named CI failure `exact-debt-ledger` at exact head `5351e79bf0e4` (clean tree). Witnessed driver logs (check-0..4): uv sync, ruff, format (8043 files), 67 AC tests, suite inventory — all green.
- Re-ran every gate with CI's exact argv read from `.github/workflows/vulture-ratchet.yml`/`quality.yml` (not from the retro): `check-ratchet-provenance.py` (RATCHET_BASE_REV=origin/develop → OK, 60 consumers), `check-shipped-surface-truth.py --require-clean` (complete), `check-reachability.py` (1632 modules / 75 unreachable, exit 0), `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` (ok 3), `capture-baseline-provenance.py --mode verify` (3 artifacts reproduce).
- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: candidate ledger terminal-correct — the "Candidate ledger bookkeeping still needs attention" section is ABSENT (`candidate_deltas` empty; 5 identities banked in `68728836b2` rows 479-480/950-952; stale `sqlite_invocation_quota.py::balance` row absent from candidate, present in trusted base — informational only). Sole fatal condition remains: 5 identities unauthorized at trusted base `b186f8b8f584` — gate's verbatim: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first."
- Verified zero in-lane fix exists, first-hand: the 5 identities have no scan-surface readers (`grep` over `packages/*/src`: `burn_ratio`/`quoted_at_ts` are test-asserted quote provenance fields; `exchange_credits`/`credit_earnings`/`settle_report` are protocol seams — `balance()` is NOT flagged because container admission does call it, proving the seam pattern). ADR-120826-2711 forbids engine-side money-movement call sites; hive-conductor (counterparty) is outside the scan set.
- Checked develop-side resolution: `git show origin/develop:quality/ratchet-authorizations.json` → 197 vulture grants, ZERO for issue #2891 → grant still not landed.
- Checked develop sync: `git merge-tree origin/develop HEAD` → content conflicts in `protocols/__init__.py`, `router/scorer.py` (develop's `e7bba27add` decision engine), `tests/router/test_scorer.py`, `quality/reachability-baseline.json`, `quality/stale-baseline-inventory.json` (+ ATTEMPT-RETRO.md modify/delete). Did NOT sync: the named failure is not a sync conflict, the brief's sync clause is conditional, and a sync cannot green the gate (develop tip lacks the grant) — recorded for an instructed post-grant sync lane.
- Re-proved all 4 issue ACs executably: AC suite + `agents/test_wallet_balance.py` = 96 passed; full `packages/maistro-core/tests` = 19719 passed / 1447 skipped / 9 xfailed (11m27s, exit 0).

## What worked
- Reading `_enforce_trusted` (scripts/check-vulture-baseline.py:289-390) before interpreting output: the two titled delta sections separate develop-side authorization (fatal) from candidate bookkeeping (clean) — no ledger edit was made, preserving byte-faithfulness.
- Full-battery re-execution at this head gives the supervisor fresh, self-derived evidence rather than inherited claims.

## What didn't
- `exact-debt-ledger` stays red from this lane by construction (6th consecutive first-hand confirmation): authorization reads from the merge base (`ratchet_provenance.load_authorizations` at `trusted_ref.base_sha`), base `b186f8b8f5` and develop tip `0857318467` both lack the 5 keys, and the identities are issue-required, test-asserted surface with no legitimate elimination.

## What might work next
- Supervisor CI-repair round on develop (unchanged consensus, now 6x verified): append the 5 keys to `quality/ratchet-authorizations.json` under `vulture` on develop (owner @BlakeMatthews-dev, issue #2891, reason: issue-required protocol seam + quote provenance). The gate then greens here with zero edits (candidate ledger already banks all 5).
- Then an instructed develop-sync lane on this branch: resolve the 5-file conflict set above (scorer conflict is semantic — develop's decision engine `e7bba27add` vs this lane's shadow-price overage term `cdc103678c`; re-derive reachability/stale-baseline via full `capture-baseline-provenance.py --mode capture`).
- Downstream per issue: #2888 `settle_report` wiring, #2893 fee tiers, Stronghold conformance port.

---
## Historical appendices (full text preserved in git history)
- **#2891 validation round 5** @ `5351e79bf0`: verifier checks re-proven at `2543acb3f0` (67 AC tests + 19730 core tests + full gate battery); terminal state re-confirmed (5th).
- **#2891 salvage round 4** @ `acf2d7111b`: develop sync `b186f8b8f5` #2901; capture-re-derived reachability 1631→1632 + stale-baseline digest.
- **#2891 CI-repair round 3** @ `5c5400c340`: trusted-vs-candidate delta distinction established; two-merge rule proven at `ratchet_provenance.py`.
- **#2891 round 2** @ `51a094d5fa`: develop #2905 sync; `sqlite balance` prune identified as develop's trusted bookkeeping.
- **#2891 round 1** @ `fcddf2bad4`: the implementation — shadow price feed (`quota/shadow_price.py`), exchange seam (`protocols/exchange.py`), admission refusal, scorer wiring; inventory note `api-credit-exchange-2891-c8580af3.md`.
