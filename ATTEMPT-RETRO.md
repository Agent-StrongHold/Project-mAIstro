# ATTEMPT RETRO — lane L2724 (verification round, job 4d00c19d0d554c90b4b76bd982fa7702)

## What I tried
- Found the round's real blocker: the prior provider_error attempt (`5864b8a9`) died **mid-merge** of develop base `321354779f` — `ATTEMPT-RETRO.md` conflicted (both lanes write the same root filename), `docs/planning/epic-27-slices.{md,json}` staged. Completed the merge in place: resolved the conflict to this lane's retro (lane convention, no checkout/restore/clean), kept the staged L27 planning docs, committed merge `cab45d1de2`. Develop-side delta verified zero product code (`git diff --stat HEAD...MERGE_HEAD`).
- Re-executed (not inherited) the full #2724 battery at `cab45d1de2`: `uv run ruff check .` + `ruff format --check .`; 8 CI gates (`check-route-permissions.py`, `check_enumerations.py`, `check-enumerations-provenance.py`, `check-public-routes.py`, `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`, `check-radon-baseline.py`, `check-reachability.py`, `check-suite-inventory.py`); `scripts/check-external-interaction-certification.py`; certification+vectors suites (188 passed, 1 xfailed); strict-xfail liveness under `--runxfail` (1 failed = boundary live); the 11-file #2724 pack (121 passed, 33 skipped); real-PG legs on fresh scratch DB `maistro_cert2724_cab45d1d` (alembic → 077, 33 passed 0 skipped, DB dropped); AC3 anchors (277 passed, 8 skipped).
- Recorded the round in `docs/testing/issue-2724-current-attempt.md` (top section); no inventory-note delta needed (`check-suite-inventory.py` 21 suites match; no test nodes changed).

## What worked
- Salvaging the in-progress merge instead of restarting: one conflict, resolved per convention, committed as `cab45d1de2`.
- Every gate and suite reproduced green byte-for-byte at the merge head; real-PG legs passed fail-loud (`MAISTRO_REQUIRE_PG_LEGS=1`) after `alembic upgrade head` → revision 077 on scratch DB at `127.0.0.1:5433`.
- Certification probe: **ADMISSIBLE, landed=9/9, missing=none, certified=False**; `exit_ready=false`, `candidate_sha=null`, claims `{}` — honest.

## What didn't
- Issue closure itself: AC4 (hosted CI green at a pinned candidate SHA + deployed Entra/Google UAT) is UNVERIFIED — workers may not push or mutate GitHub, and no live Entra/Google provider test bed is reachable from this lane.
- Gap (1): shipped OIDC producer composition (`OAuthLoginService.authenticate_external_principal`, `packages/hive-conductor/backend/services/oauth_login.py:632`) has no production consumer; wiring it is the A2/A6 slice owner's base-authorized deliverable (a lane-level wiring inverts substrate→reference-app and was proven broken in round `5486024510`/`9608d72475`).

## What might work next
- Supervisor: push this branch and confirm hosted CI green at `cab45d1de2` (no C901/route/enumeration/vulture failures expected — all local ratchets pass at CI args).
- A2/A6 slice owner: land the OIDC producer composition with its own base-authorized grants, then flip `exit_ready` per the ledger contract (merge commit preserving candidate ancestry, never squash+delete).
- Execute deployed Entra/Google UAT at the pinned candidate SHA, publish AC-by-AC evidence, mind the `74cd849000` commit-message closure hazard (squash-merge safe; rebase-merge auto-closes #2724).
