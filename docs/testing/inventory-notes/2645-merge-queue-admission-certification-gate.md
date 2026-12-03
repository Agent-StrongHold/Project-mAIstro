---
inventory-delta:
  tests/: +41
---

# 2645 merge-queue admission certification gate

Issue #2645: refuse WIP/claim-stake PRs without certification evidence, and
couple a certified merge to its issue. The #2613/#2630 pattern — claim-stake
work merged while its issue sat uncertified — was possible because the
admission scan read almost nothing a work-start claim says, and because the
campaign's progress template avoids closing keywords, so certified merges left
their issues open with no evidence-cited close.

Changes:

- `scripts/merge_queue_certification.py` (new): the markers both controllers
  classify with — claim-stake title/body rules, the certification-contract
  marker, evidence-note and develop-SHA citation rules, linked-issue
  extraction. Side-effect-free; loaded by file path from both controllers
  (the autonomous-merge policy pattern).
- `scripts/check-enqueue-merge-queue.py`: refuses admission on `WIP:` /
  `Draft:` / `claim-stake` title prefixes and the body 'do not review yet'
  marker (`_pre_evidence_hold`, actionable reasons); holds a PR whose linked
  RECERT-class issue lacks certification evidence — an evidence-note path and
  the verified develop SHA in the PR body — before policy evidence is spent
  (`_certification_hold`; the contract is read from the issue's comments too,
  because #1199's contract lives only there); posts the admission note
  ("PR #N admitted — certification evidence claimed") on each linked issue of
  a freshly accepted enqueue, best-effort (`_notify_admission`).
- `scripts/check-merge-queue-issue-reconcile.py` (new): the merge half of the
  coupling. After Gates Ran reports a develop push, closes each open linked
  issue the merged PR certified, citing the evidence note and the verified
  develop SHA; never closes without evidence (the #1199-rejected pattern) —
  absence is logged loudly and the issue stays open.
- `.github/workflows/enqueue-merge-queue.yml`: `issues: write` for the
  admission note and the reconcile; `published-gate` exposes `may_reconcile`;
  new `merge-reconcile` job gated to a Gates Ran completion on a develop push
  (`github.event.workflow_run.event == 'push'`). Triggers unchanged.
  Repair round: the reconcile originally gated on a `gates_green` output read
  from the `gates-ran` status of the pushed SHA — but the gates-ran publisher
  (gates-ran.yml `publish-gates-ran` job `if`) runs only for
  `pull_request`/`merge_group` completions, so the squash commit a queue
  landing pushes to develop never carries that status and the gate could
  never hold: the reconcile was dead code, and the certified-close acceptance
  would have passed its unit tests and never fired in production. The gate is
  now structural (`may_reconcile` = a valid-SHA push event): a develop
  landing is a merge-queue verification product by construction (SQUASH per
  `.github/merge-queue.json` behind branch protection), and the reconcile
  re-checks every guard itself — it only closes open issues whose merged PR
  body cites evidence and whose closure-eligibility record agrees. Pinned by
  `test_merge_reconcile_gates_on_the_landing_not_an_unpublished_status`, which
  fails against the pre-repair wiring.
- `quality/workflow-inventory.json`: the `enqueue-merge-queue` rationale now
  states the certification gate and reconcile duties (triggers untouched, so
  the declared trigger list still matches the file).

Tests (all in the root `tests/` tree; 16 added to
`tests/tools/test_enqueue_merge_queue.py`, 11 in the new
`tests/tools/test_merge_queue_issue_reconcile.py`; no tests removed or
renamed, no parametrization):

- WIP/Draft/claim-stake titles and the 'do not review yet' body are refused
  with an actionable hold naming the fix, while title lookalikes ("WIPed
  state machine", "Drafty: notes") and review-ready prose stay admissible;
  both refusals fire before `statuses` or policy evidence is read (the fake
  API raises if they are).
- A PR linked to a RECERT-class issue without evidence is held before policy
  assessment; the same PR with an evidence-note path plus develop SHA is
  enqueued and notes its issue exactly once per fresh acceptance (an
  already-requested head is never re-noted; a failed note does not fail the
  controller). A closed or non-issue linked number never holds admission,
  and a bare `#N` mention fetches nothing at all. Closing keywords in the
  two spellings GitHub itself closes on — `Fixes owner/repo#N` and
  `Closes https://github.com/owner/repo/issues/N` — couple the issue only
  when they name this repository (the same rule
  `check-closure-targets.closing_targets` applies), so the same-repo
  qualified form holds an uncertified PR exactly like the template link,
  while a cross-repo `Fixes` couples nothing.
- Certification evidence requires both halves (note without SHA = unverifiable,
  SHA without note = untestable claim); hex-looking prose away from a develop
  mention is not a SHA.
- The reconcile closes only PRs the push actually merged
  (`merge_commit_sha` == the pushed head), cites the evidence before closing,
  never re-closes a closed issue, skips PR-number refs, and no-ops on a
  direct push; env validation refuses an unusable `MERGED_SHA`.
- A close additionally passes the closure-eligibility record CI already
  applies to closing keywords (`check-closure-targets.problems_for`): an
  epic with unticked criteria and a parent with open children stay open
despite evidence, and an unknowable eligibility record fails closed
(never assumed eligible).

New tests fail against the pre-gate controller (missing `claim_reasons` /
`CERTIFICATION`, `api.issue` never consulted) and pass against the gated one.

Coverage repair round (CI head 5be6925da, "Coverage gate (publish-set floor +
diff coverage)"): the first round's tests stubbed the GitHubApi objects, so the
diff-coverage gate scored the changed production lines at 73.7%
(`check-enqueue-merge-queue.py`) and 83.0% (`check-merge-queue-issue-reconcile.py`)
against the 90% per-file floor. The repair exercises the real code paths the
first round only stubbed — the API transport (404 classification, unexpected
shapes, the admission-note POST), the not-recert-class skip in
`_certification_hold`, the base-moved hold in `_finish_admission`, the loader
guards, the reconcile's real request handling and page-bounded sub-issue scan,
and `main`'s token/repo/SHA env contract including the `__main__` entry —
14 tests added (9 to `test_enqueue_merge_queue.py`, 5 to
`test_merge_queue_issue_reconcile.py`; delta above updated 27 -> 41). No
production code changed in this round: every uncovered line was reachable
behavior worth pinning, not dead code. Verified locally with the gate's exact
command: `check-diff-coverage.py <coverage.xml> --base 22a01826727e` reports
"every measured file this change touches is at or above 90% lines / 80% branch
arcs".
