---
inventory-delta:
  tests/: +13
---
# #2724: a closure claim's candidate SHA must be this tree or in its past

Adds 13 nodes to `tests/test_external_interaction_certification.py`:

- `TestCandidateHistory` (8): the probe's vocabulary is exactly four relations;
  `unresolved` (no commit) and `unrelated` (a commit on a branch this tree does
  not descend from) are each refused with the SHA named; `tree` and `ancestor`
  clear the check (2 cases); an answer outside the vocabulary is refused; the
  probe is asked about the claimed SHA and the tree under test, in that order;
  `history` is a required argument, so no probe can certify by omission.
- `TestLedgerGateRuns::test_gate_run_refuses_a_candidate_outside_this_history`
  (2 cases) through the wired `--gate` run: the same ledger that certifies in
  `test_complete_claim_certifies_the_candidate` fails with exit 1 once its
  candidate is `unresolved` or `unrelated`.
- `TestGitHistoryProbe` (3): the real probe against a throwaway repository
  holding all four relations (tree, abbreviated tree, ancestor, unrelated,
  unresolved); a tree candidate that is no commit anchors nothing; the checkout
  running the gate can answer `HEAD`/`"a" * 40` for itself.

## Why

`verify_ledger` accepted any 7–40 hex string as `candidate_sha`. Against the
unmodified tree at `e2807790b5` a ready ledger naming `"a" * 40` — no commit in
any repository — made `scripts/check-external-interaction-certification.py
--gate` exit **0** with verdict **CERTIFIED** (composition landed 9/9), while the
report attributed the result to `HEAD`; reproduced on a full `git archive` export
of that head so the composition evidence was identical. AC4 is "publish the exact
SHA" and the gate's docstring already promised to verify the claim "against this
tree (candidate SHA, …)", but nothing resolved that SHA in git.

The gate now requires a `history(candidate_sha, tree_sha)` probe, answered by
`git rev-parse --verify --quiet <sha>^{commit}` and `git merge-base --is-ancestor`
— the two primitives the #2557 exit gate already trusts for linked commits — and
refuses anything but `tree` or `ancestor`. The probe is a required argument of
`verify_ledger`, not a default, so a caller that cannot answer cannot certify.

Operational consequence, stated in the CLI docstring: the ledger commit records
the result, so the tested commit is always the ledger's ancestor and stays
reachable while the branch exists. If the closure PR is squash-merged and its
branch deleted, the step goes red on `develop` until the ledger is re-pinned,
with a fresh battery run, at the merge commit; merging with a merge commit needs
no re-pin.

No product code, claim or `exit_ready` state changes. `exit_ready` stays `false`.
