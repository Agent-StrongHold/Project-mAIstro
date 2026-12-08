---
inventory-delta:
  packages/maistro-core/tests: +98
  packages/hive-conductor/backend/tests: +15
---

# external-interaction-surface-2720

Schema-driven external interaction surfaces (#2720, epic #2703 A7). Two new
files, no existing case removed or renamed; the counts move by the number of
collected node IDs each adds (`pytest --collect-only -q`).

## `packages/maistro-core/tests/test_external_interaction_surface.py` (+98)

The library contract, mapped to the issue's acceptance criteria. Positives and
negatives are separate cases so a regression names the property it broke.

- **Closed-vocabulary rendering**: every declared input type reaches the page as a native control keyed by its own name (`<fieldset>` for the three choice shapes, `type="file"` + `accept` for an upload, `<textarea>` for the editor, `type="number"` with `min`/`max`), so a schema type cannot silently render nothing;
- **Anti-drift, not mocks**: `test_human_pause_reasons_are_exactly_the_projected_ones`
  pins this module's mirrored `paused_reason` vocabulary to
  `maistro.graph.nodes.base.HUMAN_PAUSE_REASONS` (the mirror exists because the
  UI layer holds no import edge into canonical execution truth, #981 — the same
  posture `maistro.extensions.ui` takes for the cancellable Run-status set), and
  `test_surface_intents_are_existing_governed_seams` pins that every resolution
  names a route already in `GOVERNED_ROUTES` under `/v1/hitl/` — no parallel
  settlement seam.
- **AC1, versioned + accessible**: only envelope version 1 renders (0/2/"1"/null
  rejected); every in-scope kind parses and renders; the page is asserted
  structurally — `<!doctype html>`, `<html lang>`, `<main aria-labelledby>`, one
  `<h1>`, `<fieldset>`/`<legend>` per option group, explicit `<label for>` per
  control, `aria-describedby` wired to the help and error slots,
  `aria-required`/`required`, `role="alert"` + `aria-live="assertive"` status
  region, native constraint attributes (`maxlength`, `min`/`max`, `accept`,
  `multiple`), and a rejected submission re-rendered with `aria-invalid` and its
  errors beside the control that caused them.
- **AC1, conditional decisions/questions**: a conditionally required question is
  enforced server-side; the visibility computation is shared by the descriptor
  and the validator (`visible_fields` agrees across both doors); an answer to a
  question the surface did not ask is dropped and recorded in `ignored_fields`
  rather than believed; every closed operator (`equals`, `not_equals`, `one_of`,
  `not_one_of`, `present`, `absent`) is exercised with its expected outcome.
- **AC1, input validation** (parametrized, 11 cases): number bounds/non-numeric/
  NaN, min/max length, choice membership, repeated multi-select options,
  non-boolean answer, control characters in text, wrong JSON type; plus the
  normalizing path (`"7"` → `7`, `"on"` → `True`) and the undeclared-key refusal.
- **AC1, uploads** (parametrized, 13 negatives): path traversal, the
  `report.pdf.html` double-extension spoof, a bare `.svg` name, over-long names,
  control characters, a media type outside the platform allowlist, a media type
  outside the surface's own `accept` list, extension/type contradiction,
  zero/non-integer/over-ceiling size, a non-sha256 digest, undeclared
  declaration keys; plus count-bound refusal, whole-response refusal on one bad
  upload, a receipt-only success path that provably holds no bytes, and the
  `attachments` payload shape the host forwards.
- **AC1, untrusted content**: script-bearing titles, instructions, labels, and
  option values are escaped in every sink (counted, not sampled); a quote in
  untrusted content cannot break out of an attribute; an `<img … onerror=…>`
  option survives only as inert escaped text.
- **AC2, no client-side authority**: reserved canonical keys are refused
  (parametrized over the real `RESERVED_ANSWER_KEYS` slice, plus `_pause`,
  `paused_reason`, `expected_approval_request_id`, `status`, `run_id`); the
  resolved target comes only from host arguments (`run_id=""` resolves to
  nothing); a withdrawal carries an empty body; an intent outside the governed
  table and an unattributed principal are refused; the rendered page has no
  `<script`, no inline handler, no anchor, no login/signup affordance, and the
  transport hardening is asserted exactly (`no-store`, `nosniff`,
  `no-referrer`, `script-src 'none'`).
- **AC3, scope cannot widen by hostile schema** (parametrized, 13 authority keys
  at two nesting levels): a document may not name a route, method, URL,
  permission, run id, script, regex/pattern, callback, receipt, token, or
  sandbox; unknown keys are refused at every level; the type vocabulary is
  closed (`html`, `file_upload`, `script`, `iframe`, `secret` rejected); the
  ceilings are narrow-only (`MAX_FIELDS + 1`, `max_bytes` over the server
  ceiling, >6 decisions, >40 conditions); a field may not be named after
  canonical state; conditions may only reach over declared input, may not gate
  an upload slot, and may not cycle; an approval cannot be authored without a
  way to refuse it, and a non-approval cannot declare `approved`.
- **Canonical pause projection**: each human pause reason projects its documented
  shape (choices → single choice, `yes_no` → boolean, review → editor carrying
  the draft, json → textarea), a host deadline travels into the surface, an
  unknown reason and blank identifiers fail closed, and an `approval_request_id`
  present in the pause payload never reaches the projection.

## `packages/hive-conductor/backend/tests/test_hitl_external_surface.py` (+15)

The same contract over HTTP on the shipped door (`routes/hitl.py`'s
`GET /v1/hitl/{run_id}/{node_id}/surface`), driven against the app's own
`DurableRunStore` rather than a mocked method — the route's real behaviour,
including its authorization and refusal statuses, is what these cases pin.

- the rendered page is 200/`text/html` with the canonical question as `<h1>`,
  the versioned schema stated, the declared choices as labelled radios, and
  `Cache-Control: no-store` + `X-Content-Type-Options: nosniff`;
- **the CSP finding**: the app-wide security-header policy is *not* replaced by a
  surface response (asserted: the host floor's `form-action` is still present),
  and the surface's own stricter floor rides in the document's meta element —
  CSP policies stack rather than override, so a proxy that drops the header
  still cannot turn the page into an execution surface. Pinned deliberately so
  a future "simplification" that drops the meta is caught;
- the form posts to exactly one action, the existing `/answer` seam, and an
  answer submitted through that seam still settles the pause (200) — the
  surface adds no second door;
- **no tokenless form settlement path** (`test_no_form_encoded_settlement_door_exists`):
  the same seam refuses the encodings a script-free browser form can produce —
  `application/x-www-form-urlencoded` and `multipart/form-data` both 422 — and
  the pause survives both refusals to be settled once, through the JSON contract
  the product's own UI uses. #2720 ships the surface representation; the host
  that carries a visitor's submission is #2719's scoped gateway, whose own
  acceptance criteria name the CSRF defenses a cookie-authenticated form door
  would need. This case pins that the shipped door grew no such path in the
  meantime, so "the surface adds no second door" is an executed claim rather
  than a reading of the HTML;
- the durable approval receipt (`approval_request_id`) is never disclosed into
  the page, and an approval answer without the receipt is refused by the seam;
- a submission naming `_pause` is refused 422 at the door — no client-side
  authority, end to end rather than as a library unit claim;
- node-authored `context_markdown` arrives escaped, never as script markup;
- a graph payload that tries to widen its own surface (object-shaped
  `response_kind`, over-long choices, injected `run_id`/`status` keys) renders a
  single plain answer field and leaks none of those values into the page;
- a review pause renders an editable `<textarea name="revision">` seeded with
  the draft;
- a machine wait and an unknown run both get the door's single 404 refusal (no
  existence oracle), an elapsed `resume_at` gets 410, an unparsable `resume_at`
  renders without a deadline, an unprojectable pause reason gets 409 rather than
  a guessed page, and an unscoped principal gets 403.

No production behaviour outside the new route was changed by this issue; the
existing HITL door cases are untouched.

## CI repair round (head `7cfad75fe1be`)

Two gate failures were reproduced at the candidate SHA and fixed without
weakening anything:

- `Quality / Enumeration coverage` and the `enumerations` step inside
  `exact-debt-ledger` failed on a new gap, `core_surface::maistro.interactions`
  ("importable module absent from CORE_PUBLIC_SURFACE"). `scripts/check_enumerations.py`
  reads that list out of `scripts/verify-wheel-imports.py`, so the fix is the
  one the ratchet accepts: the module is now *declared* public surface rather
  than the gap being banked. `quality/enumeration-baseline.json` is unchanged —
  the tolerated count returned to the trusted base's 1 by fixing the gap.
- `lint-and-type-check` and `Quality / Mypy strict` failed on
  `_vulture_whitelist.py:695: Unused "type: ignore" comment`. The entry is kept
  (Vulture does report `packages/maistro-core/src/maistro/interactions/external_surface.py:446:
  unused method 'is_expired'` without it — verified by removing it and
  re-running the ledger), and only the unnecessary ignore was dropped: unlike
  its siblings, `is_expired` is a real method rather than a declared field, so
  the reference type-checks.
- The `JS supply chain` cancellation at `24b2c69bf7` was registry/runner
  infrastructure (its own log shows `audit exit 0` for all three surfaces
  before `The operation was canceled`); the same check is green at
  `7cfad75fe1be` and needs no code change.
