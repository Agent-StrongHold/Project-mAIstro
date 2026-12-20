---
inventory-delta:
  tests/: +78
---

# 2724 A10 external-interaction certification gate

Issue #2724 ([M3][A10]) is epic #2703's exit gate: it certifies the shipped
external-interaction production path that slices A1-A9 land and adds no feature
scope of its own (`docs/planning/epic-2703-slices.md`, slice 7: "No new feature
scope; proves the shipped composition"). Four verification rounds on this lane each
re-derived the same blocker by hand — greps, an ad-hoc heredoc composition probe, a
pytest run — and each round had to re-check the previous round's prose because none
of it was reproducible (round 3 found rounds 1-2 claiming "no open PR implements any
of them" while five draft PRs existed). The blocker was real every time; the
*evidence procedure* was the part that kept failing.

Changes:

- `scripts/external_interaction_certification.py` (new): the evidence model. A
  nine-row `PREREQUISITES` table (A1 -> #2705 ... A9 -> #2722, in the epic plan's
  dependency order), the issue's AC1-AC4 plus its definition of done, and pure
  functions that classify each prerequisite `landed` / `partial` / `absent` and each
  criterion `VERIFIED` / `EXECUTABLE` / `BLOCKED` / `UNVERIFIED`. It separates
  **admissible** (there is a shipped surface to exercise) from **certified** (an
  executed AC-by-AC pack exists at this SHA), and states that a missing surface is a
  blocker — never a passing negative test. Side-effect-free and read-only: it decides
  nothing and owns no run, ticket, approval, identity or authorization authority
  (epic boundaries; ADR-081426-1f7c, ADR-082826-d9f5).
- `scripts/check-external-interaction-certification.py` (new): the runner. Route
  reachability comes from the **assembled composition** — each product app imported
  the way the suite imports it and its resolved `app.openapi()["paths"]` read, in a
  subprocess so an unavailable app degrades to a recorded limitation instead of a
  false "absent" — backed by the shipped-surface inventory
  (`quality/shipped-surface-truth.json` plus `shipped_surface_truth`
  `discover_backend_surfaces`, which CI already fails closed on when a route goes
  unclassified). Source markers are consulted only for the contract/identity slices
  that have no route of their own; a file path is never route evidence. A shallow
  `app.routes` walk is deliberately not used: this FastAPI version returns lazy
  included routers and under-reports (the lane's round-4 note records the mistake).
- `docs/testing/issue-2724-certification-evidence.json` (new): the closure claim, in
  the shape #2557 landed for the M3-E exit gate. `exit_ready: false` with one
  `waiting_on` row per criterion naming the prerequisite issue it waits on;
  `claims: {}`. It is filed under `docs/testing/` rather than `quality/` on purpose:
  a new `quality/*.json` state surface would also require a
  `quality/branch-independence.json` registration and a
  `scripts/check-ratchet-provenance.py` exception, and this lane adds no debt ledger,
  registry row or grant. Nothing in this file authorizes anything; it only states what
  has and has not been proved.
- `.github/workflows/quality.yml`: one step appended to the existing
  `quality-convergence` job, next to the M3-E gate, running the report. Triggers,
  job names and permissions are untouched, so `quality/workflow-inventory.json` and
  the branch-protection contexts do not move. The step is honest today (the ledger
  claims nothing, so the step passes) and it is what keeps the two scripts from
  being unreachable debt: `scripts/check-reachability.py` roots tooling at the
  workflow steps that execute it, and the reachability baseline can only grow behind
  a prior landed authorization, which a single lane cannot supply.
- `tests/fixtures/ci_quality_obligations.json`: the `quality-convergence` step
  digest list gains the one new step. The two pre-existing digests are unchanged, so
  `tests/test_ci_quality_split.py` still proves every earlier obligation survived.

Not changed: no product code, no dependency, no ADR, no SPEC, no debt ledger, registry
row or grant, no test removed or renamed. Nothing here implements any part of A1-A9 —
this lane's scope is the certification of that path, and the path still does not exist.

Tests (78 node IDs, all in the new
`tests/test_external_interaction_certification.py`; no other suite touched):

- Table integrity: the nine keys and issue numbers are exactly #2724's declared
  dependencies; every prerequisite declares a detector and maps only to known
  criteria; duplicate keys/issues, a detector-less prerequisite, a criterion naming
  an unknown slice and evidence for an unknown criterion are refused rather than
  averaged away. Every declared vector is unique and every criterion declares one.
- The absent-tree case (this SHA's actual state): verdict `BLOCKED`, every
  prerequisite `absent`, no criterion `VERIFIED`.
- The false-positive corpus the earlier rounds ruled out: member `/v1/hitl/*` routes
  and `/v1/auth/registration/invitations` are not external-interaction evidence;
  `services/registration_policy.py`'s `redeem_invitation` (#313, which *creates an
  account*) can never land A4; a file merely named `routes/interactions.py` is not a
  shipped route.
- Composition outranks naming: a shipped `/v1/interactions/...` route lands its
  slice even with no marker in source; slice vocabulary without A1's contract is
  `absent`, not progress; code without a route is `partial` and stays inadmissible.
- Evidence decides certification: all-landed yields `ADMISSIBLE` and never
  `CERTIFIED`; recorded evidence moves a criterion to `VERIFIED`; partial evidence
  leaves the rest `BLOCKED`; statuses stay inside the declared vocabulary.
- Ledger contract: `load_ledger` refuses a wrong schema version, wrong issue,
  non-boolean `exit_ready`, non-object `waiting_on`/`claims` and a non-string SHA; an
  honest blocked ledger raises no problem; a silent blocker, claims hidden behind
  `exit_ready: false`, a ready ledger without claims, a forbidden or unknown
  evidence class, a claim SHA that is not the candidate, a missing command, a
  non-mapping `covers`, a vector naming no test, and a cited test file or test
  function that does not exist are each named; complete claims over a landed
  composition certify and clear every problem.
- Runner contract: report mode exits 0 whatever the verdict, `--gate` exits 1 until
  certified, `--require-admissible` exits 1 while blocked, `--json` stdout and
  `--output` agree, `--evidence` / `--evidence-file` validate their criterion ids, a
  missing or malformed ledger is reported (exit 1) rather than swallowed,
  `--no-ledger` and `--no-composition` record that they skipped evidence, and the
  limitations list states what was *not* proved.
- Evidence-source failures: a repo without `pyproject.toml` pythonpath, an
  unparseable or marker-less composition probe, a failing app import, a broken
  shipped-surface root and a missing matrix each degrade to a limitation; the scanner
  skips non-source suffixes and `tests/` trees and yields nothing without `packages/`.
- End-to-end against a fabricated product: a real FastAPI router assembled in a temp
  repo, read through the same composition probe, flips the verdict to `ADMISSIBLE`
  (and `--gate` still fails it), while the identical corpus without the gateway route
  stays `BLOCKED` with A6/A7/A8 `partial`. Without this the blocker could have been an
  artifact of the harness rather than of the repository.
- Real repository: the scanner sees first-party non-test source only; the inventory
  yields route strings and never file paths; the computed report is self-consistent;
  the shipped ledger verifies clean against the shipped tree while certifying
  nothing; and the gate is named by a workflow, so it cannot silently stop running.
- One assertion caught a real bug while the harness was being written: a
  one-element `route_markers` tuple written without its trailing comma silently
  degraded to single-character patterns and reported `/admin/strikes/*` as landed A7.
  `test_every_evidence_string_traces_to_supplied_input` is why that class of bug now
  fails instead of printing confident nonsense.

`scripts/check-diff-coverage.py` measures both new scripts at 97% (lines 90% /
branch arcs 80% floors).

Reproduce:

```bash
uv run python scripts/check-external-interaction-certification.py --json
uv run python scripts/check-external-interaction-certification.py --require-admissible
uv run pytest tests/test_external_interaction_certification.py -q
```
