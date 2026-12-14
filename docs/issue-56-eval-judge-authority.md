# Issue #56: eval judge authority boundary

`score_run` scores a finished, terminal canonical Run after its execution; it
receives the scored Run ID and Workspace, not an evaluator NodeRun or Attempt.
`ModelChatEgress.complete` (`packages/maistro-core/src/maistro/capabilities/model_chat.py`)
requires `run_id`, `node_run_id`, and `attempt_id`: the scored Run ID alone
cannot supply truthful evaluator correlation. The chat scoring adapter also
has no Project ID.

Two apparent shortcuts are forbidden by this retirement's boundary:

- Mint a child Run: `mint_operation_identity` in
  `packages/hive-conductor/backend/services/governed_model.py` explicitly
  creates a canonical child Run, NodeRun, and Attempt for a control-plane
  operation. This task prohibits fabricating or minting a Run.
- Borrow the scored Run's NodeRun/Attempt: the
  `ModelChatEgress.complete` signature requires those identities, but an
  existing Attempt belongs to a different, already-executed node, not this
  post-execution scorer. Reusing it would misattribute the Invocation.

Owner decision needed: should canonical egress grow an explicit out-of-Run
Invocation shape (an evaluator identity correlated to the scored Run, not a
node), or should eval_judge remain a named reachable escape until #1036/#62
settle representation of out-of-Run callers?
