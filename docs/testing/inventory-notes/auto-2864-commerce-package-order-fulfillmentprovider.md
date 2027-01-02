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

## Repair revalidation at `bc1ba8999c59` (job `d91810d408cf`)

Scope: issue #2864, named `exact-debt-ledger` failure only. The assigned
starting tree was clean. No production code, tests, grants, or quality ledgers
were changed; the inventory delta remains +128.

Executed independently against supplied trusted base
`97241a7bb5809798bdd8c14506a092fe1ca1d68f`:

- All three `.github/workflows/vulture-ratchet.yml` checks pass:
  `uv run python scripts/check-ratchet-provenance.py`,
  `uv run python scripts/check-shipped-surface-truth.py --require-clean`, and
  `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`.
  Vulture reports 1251 findings, zero unclassified, zero never-allowlist, and
  `commerce-unused-function: 0`. No finding justifies another ledger amendment.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`:
  128 unique identities; inventory matches.
- `uv run ruff check .` and `uv run ruff format --check .`: both pass.
- `RATCHET_BASE_REV=97241a7bb5809798bdd8c14506a092fe1ca1d68f uv run python
  scripts/check-execution-lifecycles.py`: exit 1, reporting
  `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the
  trusted base and has no already-landed authorization`.

ADR-032 section 7 forbids candidate self-authorization. The lifecycle remains
blocked pending separately landed policy-owner authorization; this round does
not weaken that gate or recast the vocabulary to evade discovery.

Acceptance limits confirmed in reachable code and adjacent tests:
`widgets/order_table.py:get_order_actions` emits status-dependent metadata, not
canonical governed action dispatch. `services/commerce.py:submit_to_fulfillment`
calls the provider without an actor authorization boundary. Workspace isolation
tests are not proof of action reauthorization. `tests/test_cli.py:136` uses
generated PDFs and `StubLuluClient` (line 60), so it proves local preflight and
submission wiring, not a real finalized BookMaker export or live sandbox
acceptance. The non-book CLI lifecycle is exercised at `test_cli.py:352`.
Live sandbox DoD and governed widget actions remain UNVERIFIED. No hosted
merge-group SHA or its failing step log was supplied; local success does not
establish that the reported hosted failure is repaired on that synthetic tree.

## Repair revalidation after supplied-base merge (job `d9c323c1b408`)

Starting HEAD `4bef2257e81c` contained an interrupted merge of supplied develop
base `27748efc0258`. Preserved the incoming working/staged diffs outside the
worktree, retained both historical retrospective records, and completed the
merge as `eab3a55893b6`. Incoming RSI tests and their +12 inventory note were
kept unchanged. No production code, tests, quality ledgers, or grants were
edited in this round; the commerce inventory delta remains +128.

Fresh validation against `RATCHET_BASE_REV=27748efc0258de5cd3cdba69dbfd62c855762781`:

- CI-exact provenance, shipped-surface (`--require-clean`), and Vulture
  (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) gates:
  all exit 0. Vulture reports 1251 findings, zero unclassified and zero
  never-allowlist. No ledger amendment is justified by the observed results.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed;
  scoped suite inventory: 128 unique identities, matches.
- The four incoming RSI suites: 72 passed; RSI inventory matches 2040 unique
  identities. These validate the preserved merge inputs, not commerce behavior.
- `uv run python scripts/check-execution-lifecycles.py`: exit 1,
  `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the
  trusted base and has no already-landed authorization`. ADR-032 section 7
  still requires a separately landed policy-owner authorization.

Acceptance limits remain unchanged: `test_cli.py` generates blank PDFs and
stubs Lulu HTTP; this is not a finalized BookMaker export or live sandbox
receipt. `widgets/order_table.py:get_order_actions` supplies metadata, while
`services/commerce.py:submit_to_fulfillment` has no actor authorization
boundary. Workspace-scoped denial is not server-side action reauthorization.
These criteria remain UNVERIFIED. The named hosted failure was not reproduced
locally; hosted synthetic-merge readiness is not established by these checks.
