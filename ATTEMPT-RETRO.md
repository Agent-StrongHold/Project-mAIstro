## What I tried
- Frozen scope: issue #2724 verifier/writer round at exact head 87926140a9 (base f5bf1e6b1d), job 0bf6e298ea1742e9b72a090b7e84567a. No remote enumeration or GitHub mutations; worktree started clean.
- Read the issue, dispatch ledger waiting_on notes, gate script docstring, and CI workflow legs; built the validation plan from `quality.yml` (coverage-postgres producer, migration-suite job) instead of guessing commands.
- Reused the persisted pgvector/pg18 container from an earlier round (migrated to 077, `interaction_invites`/`interaction_settlements` present) rather than re-provisioning.
- Executed the full battery with `MAISTRO_TEST_PG_DSN` + `MAISTRO_REQUIRE_PG_LEGS=1`: server continuation (2), core interactions (116), door+restart (9), human-branch/replicas/composition (19), full runs dir (2124/4 skip), migration chain on a fresh unmigrated DB (31), gateway+graph guards (51), ci-split/topology (139), certification unit (154), production vectors (34+1xf), hive-conductor hitl-or-interaction (169).
- Ran gates with CI-exact arguments: ruff check/format, vulture (1196=1196), certification gate default (exit 0, ADMISSIBLE 9/9) and `--gate` (exit 1 as designed), suite-inventory (21 suites), durable-table inventory, reachability, radon (124=124), promotion surface, execution-lifecycles, doc-links.
- Independently audited REQUIRED_COVERAGE vector coverage via an AST name-token scan over the non-xfail test index: every AC1/AC2/AC3 vector has a naming node; AC4 `uat_evidence` has none (honest).
- Recorded the round in docs/testing/issue-2724-current-attempt.md (new dated section) and appended dated addenda to the five ledger waiting_on notes; re-ran the gate after each ledger edit.

## What worked
- All real-PG legs pass at this head with fail-loud on (no promised leg silently skipped): the durable invite store, shipped-door OIDC verification over loopback HTTP, pool-reconstruction continuation, independent branch progress, and restart/replay all hold against real PostgreSQL migrated to 077.
- The certification gate is truthful: default mode exit 0 while `exit_ready=false, candidate_sha=null, claims={}`; `--gate` exit 1. Ledger edits did not disturb this (re-verified exit 0).
- The earlier driver finding (ruff C901 on hive-conductor `lifespan`) no longer reproduces: `ruff check .` exit 0 at this head.
- No test files changed, so no inventory-note delta was required; `check-suite-inventory.py` passes with 41618 unique identities.

## What didn't
- Job directory contains **no `check-*.log` files** (dispatch-context.json, events.jsonl, manifest.json, prompt.txt, state.json only), so no driver validation could be inspected; recorded this honestly in the round note.
- AC4 remains owner-blocked and unproducible locally: a green hosted CI run at the candidate SHA requires a push (prohibited for this lane) and deployed email → Entra AND Google UAT requires a deployed provider test bed the lane does not have. `uat_evidence` has no test node, by design, while the ledger claims nothing.
- Prior attempt result.json (job 36a9720c) shows the previous run died on a provider 429 before any work; nothing to salvage beyond what was already committed at this head.

## What might work next
- Release owner: supply a completed green hosted CI run pinned to the exact candidate SHA (merge PR #2751 or re-run its workflow) and deployed email → Entra AND Google → scoped UI → policy-required exact-effect signing → canonical continuation UAT; only then flip `exit_ready: true`, pin `candidate_sha`, map `ci_evidence`/`uat_evidence` to real nodes, and let `--gate` verify the claim against the tree.
- Keep the ledger's waiting_on notes refreshed each round (as done here) so the blocker cannot go stale silently.
- When the closure claim lands, remember the ancestry rule: merge the closure PR with a merge commit (not squash) so `candidate_sha` stays reachable from develop and the gate does not red there.
