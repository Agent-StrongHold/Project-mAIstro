---
inventory-delta:
  packages/commerce/tests: +128
---
# auto-2864-commerce-package-order-fulfillmentprovider

New suite: `packages/commerce/tests` (+88) for issue #2864 (commerce package:
Order, FulfillmentProvider and Preflight protocols and widgets).

The package joins the gated inventory the same way `maistro-ext-harness`
(#974) did: a workspace member installed editable by the root dev extra, so
plain collection sees it with no PYTHONPATH repair, and a `RECIPES` row plus
this delta make its count gated from now on. Before this round the suite was
not collectable at all in the canonical environment — `uv sync --locked
--extra dev` did not install the member and `uv run pytest
packages/commerce/tests` failed with `ModuleNotFoundError: No module named
'commerce'` — so the previously claimed "89 tests pass" was true only of an
environment where the member had been installed by hand.

Suite composition (88 collected node IDs):

- `test_types.py` — Money arithmetic, ProductFormat constraints, ShippingAddress
  validation, OrderRecord status lifecycle (`can_transition_to` full table),
  CostBreakdown, PreflightResult severities, domain errors.
- `test_lulu_provider.py` — Lulu constants/formats, client token/auth flows,
  static cost estimation, provider estimate/shipping/health paths, PDF
  preflight (interior page count, bleed, cover size), and submit_order honest
  refusal of invalid shipping addresses before any provider call.
- `test_services.py` — CommerceServiceImpl order lifecycle (create/confirm/
  preflight/submit/cancel), preflight service refusal, provider registry.
- `test_widgets.py` — order table and fulfillment status presentation,
  status-dependent action metadata, widget registry. These tests do not execute
  actions through a server-side authorization boundary.

Delta history within this branch: the implementation commit recorded 89
tests; this round removed `TestValidateOrderStatusTransition` (−3) because
its subject duplicated `OrderRecord.can_transition_to`, which carries its own
full-table tests, and added `TestSubmitOrderAddressValidation` (+2) proving
the honest-refusal contract; 89 − 3 + 2 = 88.

Verification limits: the suite is unit-scoped — it exercises providers and
services through fakes and the static Lulu cost tables, not the live Lulu
API; sandbox-submission evidence remains a manual/secret-backed path. The
shell-reachability DoD (finalized artifact → preflight → sandbox order from
the shell) is not proven by this suite and stays open on the issue.

CI-repair round 3 delta: 88 -> 128 (+40). The suite now exercises the
production shell composition through a stubbed Lulu HTTP boundary. This proves
local command/service reachability, not acceptance by the live Lulu sandbox or
compatibility with an actual finalized BookMaker export; those DoD checks remain
unverified:

- `test_cli.py` (+23) — the production composition root end to end: the book
  path from a finalized PDF pair (real pypdf documents at the format's bleed
  and wraparound sizes, only the Lulu HTTP client stubbed at its boundary)
  through attach/confirm/real preflight to a sandbox print job; the honest
  refusals (remote-URL artifacts fail the order gate with ARTIFACT_NOT_LOCAL
  instead of the hollow warning-pass; unconfigured providers refuse before any
  provider call); the non-book pattern (custom format registered from the
  shell, generic preflight); session-store workspace scoping (a foreign
  session reads another workspace's order as absent and cannot submit it);
  serialization round-trips; catalog/provider/widget/table commands.
- `test_lulu_provider.py` (+11) — credential resolution through the injected
  SecretBackend (explicit args win; missing refs refuse), upload-artifact
  containment, host-format-store pricing for non-catalog formats, and remote
  cost-quote parsing.
- `test_services.py` (+6) — workspace-scoped store predicates and the
  cross-workspace submit denial; the real PreflightServiceImpl order gate
  validating local PDFs against a format and refusing remote URLs, paths
  outside the containment root, and unknown formats.

Two latent defects surfaced while writing these: OrderRecord.to_dict dropped
the raw cents fields (pricing silently lost on persistence round-trips) and
CommerceService.estimate_order_cost had no production caller. Both are fixed;
the ledger rows that banked their symptoms are pruned in the same commit.

Repair validation at starting head `f6b8b0e2dade` (job `634eaf55`):
committed conflict markers prevented every supplied driver check from starting.
After resolving the lockfile, inventory and workflow fragments, the commerce
suite passed **128 tests**, and `check-suite-inventory.py --suite
packages/commerce/tests` confirmed 128 unique collected identities with no
copied evidence. No test nodes were added or removed; the delta remains +128.
The existing five `tests/test_complexity_gate_scope.py` tests passed after the
workflow ceiling was reconciled to the measured 122-block radon ledger (the
provisional 124 ceiling correctly failed its regression assertion).

The exact vulture command, ratchet-provenance policy, shipped-surface truth,
radon, repository lint and format checks passed. Integration is still blocked:
`check-execution-lifecycles.py` refuses the candidate-only OrderStatus without
trusted-base authorization, and baseline-provenance verification reports changed
`check-reachability.py` derivation inputs. These policy ledgers were not edited.
Generated PDFs and stubbed HTTP do **not** prove a real BookMaker export reaches
the live Lulu sandbox; widget action metadata does **not** prove server-side
reauthorization. Those acceptance criteria remain unverified.

## Revalidation at `fe593be45766` (2026-12-21)

- `uv run pytest packages/commerce/tests -x -q`: 128 passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`:
  128 unique identities; inventory matches.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: 0 unclassified,
  0 never-allowlist; `commerce-unused-function: 0`.
- `uv run python scripts/check-execution-lifecycles.py`: **blocked** because
  `commerce.types::OrderStatus` is candidate-only and lacks already-landed
  authorization in trusted base `21a8223a9ce9`. The branch's `DOMAIN`
  classification does not grant itself under ADR-032's two-merge policy; no
  policy ledger change was made here.
- The suite/source still do not establish live sandbox submission or
  server-side reauthorization for widget actions. These acceptance criteria
  are unverified.
