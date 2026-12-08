---
inventory-delta:
  packages/maistro-core/tests: +80
  packages/hive-conductor/backend/tests: +31
---

# #2716 — tenant branding and promotion policy tests

## What was added

`maistro.branding` (new engine-side contract) and its two served seams: the
Workspace branding door and the restricted human-resolution surfaces. Every
acceptance criterion of #2716 gets both a positive and a negative executable
proof, and the negatives are the point: the criteria are prohibitions ("no
promotion", "cannot misrepresent"), so a test that only checks the happy path
would pass while the prohibition was being stepped over.

- `packages/maistro-core/tests/branding/test_tenant_branding_policy.py`
  (**+48**): the mode matrix (standard, tenant-configured, white-label,
  transactional-only), and the two rules that hold across all four.
  `test_the_reviewed_restricted_surface_promotion_set_is_empty` pins AC-2 at its
  source rather than only its effect: the derivation in
  `TenantBrandingPolicy.allows_promotion_on_restricted_surface` reads a reviewed
  set, so pinning the empty set is what stops a later mode from being added to
  it quietly. The identity half pins the respelling paths a naive check misses:
  `MAISTRO™` (NFKC folds the mark sign into the letters `TM`) and a full-width
  spelling both normalize to `maistro`, and `test_a_workspace_named_after_the_platform_prints_its_id_instead`
  covers the case where the *canonical* record itself claims a reserved name --
  the surface prints the tenant id instead, because an identifier is a fact and
  a borrowed name is a claim. Also covered: a declaration cannot widen a mode it
  did not choose, cannot ask `transactional_only` for an offer, refuses an
  unknown knob rather than interpreting it, rejects non-https/credential-bearing
  logo URLs, keeps the resolved policy frozen, and resolves two tenants from
  their own canonical names with no bleed.
- `packages/maistro-core/tests/branding/test_restricted_surface_projection.py`
  (**+32**): the projector itself. Promotion is refused by key *and* by a block
  declaring itself promotional (`{"kind": "promo_banner"}`, `{"sponsored": true}`),
  at every depth, in every mode. The degenerate paths are asserted deliberately:
  a wholly promotional payload still yields a surface (`test_a_wholly_promotional_payload_still_resolves`),
  a numeric field named like a promotion survives
  (`test_a_datum_named_like_a_promotion_still_reaches_the_approver`), and prose
  is never rewritten (`test_prose_is_never_rewritten`) -- because a projector
  that could withhold or edit the resolution frame would itself be gating the
  transaction, which #2704 forbids more firmly than it forbids an advert.
  Identity is stamped, not accepted: every `_`-prefixed key, every
  approver/tenant/brand claim, and a foreign `workspace_id` are dropped, and the
  one `_branding` block carries the server-resolved tenant, mode, platform mark,
  and the canonical decision authority. Violations are reported by path with the
  value absent (`test_violations_are_reported_by_path_and_not_by_value`), so the
  scrubbed copy cannot reappear in a log a different audience reads.
- `packages/hive-conductor/backend/tests/test_tenant_branding_policy.py`
  (**+31**): the same contract over the real HTTP app, plus the
  service-level fail-closed paths no route can reach.
  `PUT`/`GET /v1/workspaces/{id}/branding` answers with the *effective* policy
  (so `promotion_on_restricted_surface` is `false` in the API for every mode,
  not just in the renderer), refuses a non-owner, an invisible Workspace, a
  rejected declaration, and -- in
  `test_a_rejected_declaration_leaves_the_stored_policy_alone` -- leaves the
  previously stored policy untouched rather than half-applying. On the door
  side, `HOSTILE_PAYLOAD` does everything AC-2/AC-3 forbid and none of it
  survives `GET /v1/hitl/pending`, `GET /v1/hitl/{run}/{node}`, or the Attention
  projection (Attention carries the pause payload as evidence, so it is the same
  surface and goes through the same call). `test_the_scrub_is_audited_by_path_and_not_by_value`
  requires the door to *say* it dropped content -- three codes, one per rule --
  and that the dropped marketing copy is absent from the audit row.
  `test_a_scrubbed_surface_is_still_answerable` posts the real answer after the
  projection and asserts the pause settles, which is the AC-2 half that a
  renderer-only test cannot show: stripping the advert must not break the door.

## Modified test (no count effect)

- `packages/hive-conductor/backend/tests/test_workspace_authority.py`:
  `test_presentation_fields_never_restate_canonical_identity` now includes the
  `branding` field in the reviewed projection set and adds an assertion that the
  branding declaration owns no workspace, name, or membership field. This is a
  tightening of that invariant's census, not a waiver: the pre-existing
  prohibition on `name`/`members`/`created_at` still passes, and the new
  assertion pins the declaration's field set so it cannot grow into a second
  identity owner without a visible change.

## Non-test surfaces (no suite-count effect)

- `packages/hive-conductor/frontend/src/api/types.gen.ts` is regenerated
  (`npm run gen:api`) for the two new routes, per #1048.
