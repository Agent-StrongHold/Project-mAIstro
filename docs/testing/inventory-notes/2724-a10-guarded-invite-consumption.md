---
inventory-delta:
  packages/maistro-core/tests: +8
  tests/: +1
---
# #2724: guard invite consumption at the write boundary

A real pre-repair execution of the suspending-store requirement recorded **eight
settlements for one use**. Repair the existing `record_use` contract, not the
scheduler or authorization model: atomically reject non-ACTIVE or exhausted
invites, and translate a lost consumption race to the gateway's uniform refusal.
A delayed `mark_settled` must preserve a winning revocation.

Core cases cover four closed/exhausted states without mutation, concurrent
consumption with budgets one and three, revocation after resolve but before
consumption (event-coordinated), and revocation before delayed status marking.
The existing HTTP suspending-store probe is now an ordinary regression with
budgets one and three (+1 collected case, no weakened assertions). It requires
exact winner/audit/use counts, uniform 404 losers and distinct recorded offers.

This is **not certification evidence** for a persistent backend. The HTTP probe
still wraps the reference store. No durability, atomic audit transaction,
expiry-at-write check, verified external identity, exact-payload signing,
canonical graph continuation, deployed provider test, hosted CI or UAT is claimed.
The remaining strict expected failures and certification hold stay intact.

Initial validation: core interactions + server gateway + HTTP production vectors
**111 passed / 3 xfailed**. The original suspending-store probe failed before the
repair with eight settlements. Loading the exact starting-HEAD `record_use` and
`mark_settled` methods into the current test process (no file restoration) makes
**all ten guarded-consumption cases fail**; eight are new core cases, two are the
promoted/expanded HTTP regression. Full-tree ruff check and format check pass.
Logs: job `b6702359bf5e49f5b3ca8f5ae980125f/{race-before,guard-mutation,targeted,ruff-check,ruff-format}.log`.

Broader validation: certification/CI contract pack **323 passed / 3 xfailed**;
internal HITL pack **1082 passed / 76 skipped / 4 xfailed**; real-PG canonical
settlement/independent-branch pack **13 passed / 1 xfailed / 0 skipped**. All 21
suite inventories match after correcting the core suite key (no trailing slash).
Doc links, backlog, merge-marker, test-duplicate and contract-marker gates pass.
CI-exact certification preflight remains ADMISSIBLE, not certification. CI-exact
radon and Vulture scans pass against base `47fe63e702418cf271e00f80511f27ace619173c`
with no ledger or grant changes.

ADR reconciliation: accepted ADR-081226-a66b and ADR-082526-237d retain all
Run/NodeRun/Attempt and traversal authority. ADR-120826-b7f4 is Proposed, not
accepted. Invite use-budget enforcement stays in its existing store primitive;
no competing execution, event, authorization or Goal authority is introduced.
