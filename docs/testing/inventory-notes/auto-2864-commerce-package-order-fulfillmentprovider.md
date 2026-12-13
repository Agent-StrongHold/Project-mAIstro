---
inventory-delta:
  packages/commerce/tests: +88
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
- `test_widgets.py` — order table and fulfillment status widgets, governed
  action authorization, widget registry.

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
