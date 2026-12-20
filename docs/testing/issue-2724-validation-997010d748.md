# Issue #2724 — develop sync to `330ca84812`, provenance re-baseline, retention-note truth repair

Lane `L2724`, verifier/writer round, head `997010d7488d044548b88ab5997a045f053385f9`
(merge of `origin/develop` `330ca84812cf0ec04d6b28044772de45d4030ffd` into the lane at
`82f323b04fc5f23ff2ebaef6d185dfa8f891bb15`). Job `980464b171c2479ca1c0c1d5bde240ae`.
No GitHub mutations; no source/product behavior changed; the certification ledger's
`exit_ready` stays `false` with empty claims.

## Driver checks

The job directory contains no `check-*.log` files (only `dispatch-context.json`,
`events.jsonl`, `manifest.json`, `state.json`), so every check below was executed
locally at the recorded head.

## What this round changed (and why)

1. **Develop sync.** `origin/develop` moved to `330ca84812` (#2898, stale-baseline
   gate). Merged into the lane branch; the only conflict was `ATTEMPT-RETRO.md`,
   resolved per the house pattern (this lane primary, other lanes' retros preserved
   as historical appendices; full texts in git history). Merge commit
   `997010d748`. `git diff --numstat origin/develop -- quality/` before this
   round's ledger edits showed only the lane's own branch-owned
   `durable-table-retention.json` rows (interaction_invites / interaction_settlements,
   alembic 077) — no lost rows.
2. **Provenance re-baseline (tool-driven, not hand-edited).** The #2898 provenance
   step (`uv run python scripts/capture-baseline-provenance.py --mode verify`)
   failed on the merged tree:
   `FAIL: quality/reachability-baseline.json: _generated_from is '1628 production
   modules', walk says '1634 production modules'` — this lane's branch-owned
   production modules (maistro.interactions.*) legitimately grew the module
   universe. Re-baselined with the designed tool:
   `uv run python scripts/capture-baseline-provenance.py --mode capture` (full
   mode; the `--only` variant rewrites the whole inventory with one row, so it
   was not used for the final state). Only
   `quality/reachability-baseline.json` (`_generated_from` 1628→1634) and its
   `quality/stale-baseline-inventory.json` sha256 row changed;
   `quality/model-egress.json` and `tests/golden_baselines/manifest.json`
   re-derived byte-identical. The reachability ratchet itself was already green
   pre-re-baseline (75 unreachable, set unchanged) — the ratchet semantics are
   untouched; this is the documented re-capture flow, not a grant.
3. **Retention-note truth repair.** The lane-owned
   `quality/durable-table-retention.json` row for `interaction_invites` still
   claimed the door "persists the raw bearer credential at rest (token TEXT NOT
   NULL + unique index, alembic 077)". That is stale: alembic 077
   (`alembic/versions/077_interaction_invites.py`) persists only the one-way
   SHA-256 digest (`token_hash TEXT NOT NULL`, "no raw token is stored"), pinned
   structurally by `TestTokenDigestAtRest`
   (`packages/maistro-core/tests/interactions/test_pg_invite_store.py`: no token
   column in information_schema, the minted value in no committed column,
   read-back rows carry `token=''`). The note now records the at-rest half of the
   2026-12-10 divergence as CLOSED and keeps the still-true remaining divergence
   (URL query-parameter carriage, `packages/maistro-server/src/maistro_server/api/interactions.py`)
   owned by #325 with the retention decision. Structural fields
   (table/backends/owner_module/data_class/retention/deletion_path) unchanged.
4. **Worktree hygiene finding (not a branch defect).**
   `scripts/check-branch-independence.py` failed locally with
   `unclassified quality state: quality/ac-state.json`. That file is explicitly
   gitignored (`.gitignore:94`) — a locally generated AC-state artifact left by a
   prior round's real-Postgres AC run (Dec 10); a fresh checkout of
   `origin/develop` passes the same gate (verified in a temp detached worktree,
   since removed). The file was preserved to the job directory
   (`salvage-ac-state.json`), not deleted; hosted CI on a fresh checkout cannot
   see it.

## Executed validation at `997010d748`

| Command | Result |
| --- | --- |
| `uv run python scripts/check-external-interaction-certification.py --json` | exit 0; verdict ADMISSIBLE, landed=9/9, missing=none |
| same, `--gate` | exit 1 as designed (`exit_ready=false`, claims empty — a claim gate, not a scanner failure) |
| `uv run python scripts/capture-baseline-provenance.py --mode verify` | exit 0; all three artifacts reproduce their derivations and provenance |
| `uv run python scripts/check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` | exit 0; 3 artifact(s) unchanged derivation paths and matching bytes |
| `uv run python scripts/check-reachability.py` | exit 0; 1634 production modules, 75 unreachable |
| `uv run python scripts/check-ratchet-provenance.py` | exit 0; 60 quality JSON consumers, no candidate-approved expansion |
| `uv run python scripts/check-branch-independence.py` | exit 0 after removing the gitignored local artifact from the scanned tree |
| `uv run python scripts/check-durable-table-inventory.py` | exit 0 before and after the note repair; 138 tables each with a declared retention |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1195 reviewed identities → 1195 findings |
| `uv run python scripts/check-suite-inventory.py` | exit 0; 21 suite(s) match the recorded inventory (no test additions this round) |
| `uv run python scripts/check-doc-links.py` / `check-merge-markers.py` | exit 0 / exit 0 |
| `uv run ruff check .` / `uv run ruff format --check .` | PASS / PASS (8149 files) |
| `uv run pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interaction_invite_store_composition.py -x -q` | 104 passed, 17 skipped (PG-gated) |
| `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed, 5381 deselected |

## Acceptance disposition

| Criterion | Evidence / limitation |
| --- | --- |
| AC1 (no account, independent branches, restart/replay/race, revoked/forwarded links) | Locally green at this head via the composition evidence (104 passed; 17 PG-gated skips) and the recorded real-PG legs at `59fa9e59a4` with `MAISTRO_REQUIRE_PG_LEGS=1`. Production certification **UNVERIFIED**: not re-executed against a deployed provider environment this round. |
| AC2 (cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation) | Every vector holds a non-xfail naming test node locally green at this head; the shipped OIDC verifier evidence stands at `test_external_oidc_door_2724.py`. Deployed provider certification **UNVERIFIED** (AC4). |
| AC3 (internal HITL regression) | hive-conductor `hitl or interaction` 169 passed at this head; core interactions + composition 104 passed. Locally proven. |
| AC4 (exact SHA and CI/UAT evidence) | This head recorded: `997010d7488d044548b88ab5997a045f053385f9`. **UNVERIFIED / BLOCKED**: no owner-supplied hosted CI at a pinned candidate SHA and no deployed email → Entra AND Google → scoped UI → exact-effect signing UAT exists in the supplied evidence (PR #2751 still draft, `mergeable_state: dirty`; newest 728 captured comments contain only lane progress markers). |
| DoD (merged production path, AC-by-AC evidence, executable positives/negatives, no parallel authority) | Certification gate reports ADMISSIBLE landed=9/9; ledger `exit_ready=false`, claims empty. **BLOCKED** on AC4 owner evidence. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no second execution/approval/event/identity/authorization authority introduced. |

## Residual risks

- The strict gate remains exit-1 by design until the owner pins a candidate SHA
  with hosted CI and deployed UAT; nothing in this round weakens or manufactures
  that claim.
- The provenance re-baseline makes the lane branch's reachability baseline
  (1634 modules) differ from develop's (1628) until the certification PR merges;
  that is the normal re-capture flow for a branch that adds production modules
  and is re-derived by the tool, not a hand-pinned row.
- The local `quality/ac-state.json` artifact was preserved out of the scanned
  tree; regenerating it requires a real-Postgres AC-state run and would need the
  same relocation before local branch-independence runs.
