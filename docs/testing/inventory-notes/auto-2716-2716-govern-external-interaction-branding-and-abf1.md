---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +7
---
# auto-2716-2716-govern-external-interaction-branding-and-abf1

Added one parametrized case (`"https://["`) to the existing
`test_a_logo_url_that_is_not_a_plain_https_asset_is_refused` test in
`packages/maistro-core/tests/branding/test_tenant_branding_policy.py`.

This covers the new `ValueError -> BrandingPolicyError` branch in
`safe_logo_url` that catches `urlsplit` rejecting malformed IPv6 URLs.

## Repair round — delegate-contract preservation on the restricted surface

The independent review (Codex P2, `human.delegate_to_role`) found the
projection stripping a legitimate business contract: `payload` is a protected
frame key at depth 0, but the claim heuristics re-judged its *children*, so a
B2B task document — `{"company": ..., "offer_amount": ..., "sender_email": ...}`
— was projected to `{}` while canonical pause state kept the full contract.
Reviewers were shown an empty task they were asked to approve.

The fix adds one narrow carve-out to `maistro.branding.surface`: a key named
`payload` opens a **contract container**. Inside one, the identity/promotion/
foreign-tenant *heuristics* do not re-judge the fields (the contract is what is
being decided on, not surface branding); the structural rules all still hold
(`_`-prefixed server namespace, unsafe link schemes, depth bound, and a block
that *declares* itself an advert still loses the declaration and is audited).
Depth-0 `RESOLUTION_FIELDS` protection and the screened-children rule for frame
keys are exactly as reviewed before; an intermediate salvage attempt that
removed the frame protection and opened the container unconditionally broke 30
pinned tests (frame keys withheld whole, `approver_id`/`reviewer_id` screened
away at the top level) and was not shipped.

New tests, all failing against the pre-fix projector (verified by running the
core suite's projection module from the PR head in isolation):

- `test_a_delegate_contract_survives_inside_its_payload_field` — the review's
  exact payload, kept whole with zero violations.
- `test_contract_protection_is_sticky_through_nested_data` — rows/nested
  documents inside the contract are contract too.
- `test_structural_rules_hold_inside_a_contract` — `javascript:` link and
  `_pause` inside a container are still refused and audited.
- `test_a_declared_advert_inside_a_contract_is_stripped_and_audited` — a
  contract cannot declare itself an advert and be rendered as one.
- `test_the_carve_out_does_not_open_the_payload_name_as_a_laundering_key` —
  siblings of the container are screened exactly as before.
- `test_the_resolution_frame_fields_are_never_screened_away` — the approver/
  reviewer binding keys survive (guards the salvage regression, where the
  frame's depth-0 protection had been dropped).
- Served side, `test_the_write_door_refuses_an_unseeable_workspace_and_a_non_owner`
  (`packages/hive-conductor/backend/tests/test_tenant_branding_policy.py`):
  the `PUT` branding door's own 404 (unseeable Workspace) and its handler-level
  403 (a member who can see the Workspace but does not hold it — the platform
  write permission must not be an ownership bypass). This closes the last
  diff-coverage gap CI named at the previous head (`routes/workspaces.py`,
  66.7% of 6 changed branch arcs, partial at 507/509); re-measured with CI's
  own selection, the diff gate now reports every measured file at or above the
  90%/80% floors.
