---
inventory-delta:
  packages/hive-conductor/backend/tests: +7
  packages/hive-conductor/tests/e2e: +0
---

# Design Studio loop host projects canonical loop evidence only (#986, M7-A10)

Two suites, each guarding a half of the same contract: the loop-host chrome
(spine, Rubric panel, wave list, scoreboard, fence bar, lineage, pack viewers)
in `DesignStudio.tsx` is a projection of canonical APIs — the shared
inspection seam (`GET /v1/dag-runs/{run_id}`), the waiting-NodeRun door
(`GET /v1/hitl/pending`, `POST /v1/hitl/{run_id}/{node_id}/answer`), and the
pack listing (`GET /v1/design/packs`) — and every panel either names the
record that disclosed it or names why the record is not readable at this
base.

The backend contract tests (`test_design_loop_host_contract.py`) are static
source scans in the established `test_design_loop_start_contract.py` pattern:
no client timer drives pipeline stages; `lib/designLoopHost.ts` stays a pure
derivation module (no fetch, no writes); the spine stays exactly the
ADR-092926-7a01 phase set; the only fence mutation the page can issue is the
#794 HITL answer on a waiting NodeRun, guarded by a payload builder that
refuses an accept without its cited re-evaluation Attempt or (over a failing
gate) recorded rationale; and pack viewers fail closed on unknown kinds.

The Playwright spec (`design-studio-loop-host.spec.ts`) lives in the CI-run
Conductor e2e suite (`packages/hive-conductor/tests/e2e/`, next to
`design-studio-loop-start.spec.ts` — the suite `ci.yml`'s
`hive-conductor-e2e-ui` job executes, not the unowned `frontend/e2e`
directory), and fulfills each canonical route
exactly as the backend answers: chrome renders the spine/rubric/scoreboard/
fence/lineage identities from those responses; a 404 Run detail renders the
unavailable state with no chrome; park/redirect stay disabled with their
cause when their canonical prerequisites (decision ledger, revision mints)
are not mounted; accept is enabled only once the evidence discloses the
refine proposal and the completed re-evaluation Attempt, and its POST cites
exactly that Attempt; unknown and malformed artifact kinds fail closed.

Count-neutral caveats: the static scans can only pin shapes, not runtime
behavior — the runtime half is pinned by the e2e route fulfillments. The
e2e spec is a Playwright file, so it does not change the pytest collection
count recorded for `packages/hive-conductor/tests/e2e` (the `+0` above
records that explicitly, per the #370 pattern). No
claim is made here that the loop-mint surfaces (`/v1/goals`,
`/v1/creative-briefs`, `/v1/runs`) or the fence decision ledger are mounted
at this base; the chrome honestly disables with those causes, and the e2e
spec intercepts them as the 404s this base answers.
