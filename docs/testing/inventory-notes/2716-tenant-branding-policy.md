---
inventory-delta:
  packages/maistro-core/tests: +118
  packages/hive-conductor/backend/tests: +33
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
  (**+54**): the mode matrix (standard, tenant-configured, white-label,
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
  (**+64**): the projector itself. Promotion is refused by key *and* by a block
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
  (**+33**): the same contract over the real HTTP app, plus the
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

## Second round — two acceptance gaps the first review found by probe

Both were reachable through a node-authored HITL pause, so both got a served
assertion as well as a unit one. Neither is a scanner finding: each was
reproduced against the shipping tree before it was changed.

1. **A promotion named after the resolution frame reached the surface intact
   (AC-2).** `RESOLUTION_FIELDS` protects `question`, `details`, `summary`, …
   from being *dropped*, and the same `protected` flag also skipped the block
   marker rule — so
   `{"question": {"kind": "promo_banner", "headline": "…", "url": "…"}}`
   was projected verbatim with **zero** violations, while the identical block
   under any other key was dropped. The projector now separates the two rules:
   the key still cannot be withheld (never gate, #2704), but the declaring
   entries are stripped, the block's own children go through the ordinary
   promotion/identity/foreign-tenant/link rules, and the refusal is reported.
   - `test_a_banner_written_as_the_question_does_not_reach_the_surface`,
     `test_no_protected_field_can_carry_a_promotion_marker` (parametrized over
     **all 28** `RESOLUTION_FIELDS`, so the guarantee is not `question`-only),
     `test_a_block_that_is_nothing_but_an_advert_still_leaves_the_frame_answerable`,
     `test_a_protected_advert_is_reported_without_repeating_its_copy`.
   - The negative of the same rule, so the fix cannot decay into prose editing:
     `test_a_declared_transactional_block_on_a_protected_field_is_untouched`
     asserts `{"kind": "transactional", …}` still arrives with **no** violation.
   - Served half: `test_a_banner_written_as_the_question_is_scrubbed_at_the_door`
     (`/v1/hitl/pending` drops the marker and the `trial_offer` child, keeps the
     `changes` content, audits `("question", "promotional")`, and the same pause
     is then answered successfully through `POST /v1/hitl/…/answer`).
2. **A configured alias was printed as stored bytes, not as the checked text
   (AC-3).** `clean_display_name()` and `safe_logo_url()` both return the value
   the contract approved, and `resolve_tenant_branding_policy` discarded those
   returns: an alias of `" Acme\u200b\u202eDesign\u200b Co. "` — zero-width space
   plus a right-to-left override, exactly the mechanism `visible_text()`
   documents — went to the surface unchanged, so the tenant name a person read
   was not the string the reserved-identity check had compared. The resolved
   policy now carries the cleaned alias and the validated logo URL.
   - `test_a_configured_alias_is_stored_as_the_text_the_surface_prints`,
     `test_an_alias_hiding_a_reserved_name_in_invisible_characters_is_refused`
     (×3), `test_an_alias_of_nothing_printable_is_refused_rather_than_printed`,
     `test_a_stored_logo_url_is_kept_in_the_form_that_was_checked`.
   - Served half: `test_an_alias_with_invisible_characters_is_served_as_readable_text`
     — `PUT /v1/workspaces/{id}/branding`, `GET` the same door, and read the
     `_branding` block off `/v1/hitl/pending`; all three say `AcmeDesign Co.`

Net test change this round: `packages/maistro-core/tests` +38 (6 policy, 32
projection) and `packages/hive-conductor/backend/tests` +2, for the +118/+33
totals recorded above.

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

## Third round — the contract carve-out narrowed to counterparty vocabulary

The second round's delegate-contract carve-out (the `payload` container) was
itself attackable: it suspended *every* claim screen for the container's
whole sticky subtree, so the delegate shape served `approver_display_name`,
`trial_offer` prose, a foreign `tenant_id` and `brand` from inside the
contract with zero violations — the exact claims the bullets above say are
always dropped. The carve-out now suspends only the counterparty vocabulary:
contract-party words (`company`, `sender`, `merchant`, `from`, …) and the
contract's own `offer*` fields stop claiming inside a container, while
decision-holder/brand words, every other advertising word, and foreign tenant
scopes keep screening and auditing at every depth — which is what makes the
"every depth" claims above true again. Two companion fixes shipped with it:
kind/type *values* are now read against an advertisement-only vocabulary
(`trial_balance` / `offer_letter` / `referral_letter` are document genres,
not declared adverts), and the unsafe-link probe folds whitespace out before
comparing the scheme (`java\tscript:` can no longer pass). The per-test
proofs are enumerated in the branch note
`auto-2716-2716-govern-external-interaction-branding-and-abf1.md`.
