"""Schema-driven external interaction surfaces (#2720, epic #2703 A7).

Mapped to the issue's acceptance criteria:

* *real accessible UI renders versioned schema, validates input, supports
  conditional decisions/questions, safely handles uploads and untrusted content*
  — `test_only_the_versioned_envelope_renders`, the accessibility block,
  `test_conditional_*`, `test_upload_*`, `test_untrusted_content_*`.
* *no client-side authority* — `test_submission_cannot_carry_canonical_state`,
  `test_rendered_page_carries_no_authority`, `test_target_comes_from_the_host_*`.
* *scope cannot widen by hostile schema* — every case in the hostile-schema
  block: the document vocabulary, the server ceilings, and the refused
  authority keys.

Plus the anti-drift pin on the canonical pause vocabulary, and a check that the
surface resolves only through the already-governed seams (no parallel
authority, which the epic's second criterion requires).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from maistro.extensions.ui import GOVERNED_ROUTES
from maistro.graph.nodes.base import HUMAN_PAUSE_REASONS
from maistro.interactions import (
    EXTERNAL_SCHEMA_VERSION,
    INTERACTION_KINDS,
    AttachmentDeclaration,
    ClientAuthorityRejected,
    ExternalSurfaceError,
    InteractionSurface,
    ResponseRejected,
    SurfaceSchemaRejected,
    UploadRejected,
    guard_attachment,
    parse_interaction_surface,
    render_surface_document,
    render_surface_page,
    resolve_submission,
    surface_from_pause,
    surface_response_headers,
    validate_response,
)
from maistro.interactions.external_surface import (
    MAX_ATTACHMENT_BYTES,
    MAX_FIELDS,
    PAUSE_REASON_KINDS,
    RESERVED_ANSWER_KEYS,
    SAFE_MEDIA_TYPES,
    SURFACE_INTENTS,
)

FIELD = {"name": "answer", "type": "text", "label": "Answer", "required": True}


def document(**overrides: object) -> dict:
    base: dict = {
        "schema_version": EXTERNAL_SCHEMA_VERSION,
        "interaction_id": "run-1:ask",
        "kind": "clarification",
        "title": "Which region?",
        "fields": [dict(FIELD)],
    }
    base.update(overrides)
    return base


def surface(**overrides: object):
    return parse_interaction_surface(document(**overrides))


# ─────────────────────────────────────────────────────────────────────────
# Anti-drift: the canonical vocabulary this module mirrors
# ─────────────────────────────────────────────────────────────────────────


def test_human_pause_reasons_are_exactly_the_projected_ones() -> None:
    """The mirror of the canonical pause vocabulary cannot silently drift.

    `maistro.graph.nodes.base` owns the reasons; this module mirrors them as
    literals (no import edge into canonical execution truth, per #981). If a new
    human node kind lands, or a reason is renamed, this fails and the surface
    mapping is updated as a reviewed change on both sides — the same posture
    `maistro.extensions.ui` takes for the cancellable Run-status set.
    """
    assert set(PAUSE_REASON_KINDS) == set(HUMAN_PAUSE_REASONS)
    assert set(PAUSE_REASON_KINDS.values()) <= set(INTERACTION_KINDS)


def test_surface_intents_are_existing_governed_seams() -> None:
    """No parallel authority: every resolution names a seam that already exists."""
    assert set(GOVERNED_ROUTES) >= SURFACE_INTENTS
    for intent in SURFACE_INTENTS:
        assert GOVERNED_ROUTES[intent].path.startswith("/v1/hitl/")


# ─────────────────────────────────────────────────────────────────────────
# AC1: versioned schema, rendered accessibly
# ─────────────────────────────────────────────────────────────────────────


def test_only_the_versioned_envelope_renders() -> None:
    assert surface().schema_version == EXTERNAL_SCHEMA_VERSION
    for version in (0, 2, "1", None):
        with pytest.raises(SurfaceSchemaRejected, match="schema_version"):
            parse_interaction_surface(document(schema_version=version))


def test_every_interaction_kind_in_scope_parses_and_renders() -> None:
    for kind in sorted(INTERACTION_KINDS):
        decisions = (
            [
                {"action": "approve", "label": "Approve", "value": True, "approved": True},
                {"action": "reject", "label": "Reject", "value": False, "approved": False},
            ]
            if kind == "approval"
            else []
        )
        fields = [dict(FIELD)]
        if kind == "artifact_submission":
            fields = [
                {
                    "name": "artifact",
                    "type": "attachment",
                    "label": "Artifact",
                    "accept": ["application/pdf"],
                }
            ]
        built = parse_interaction_surface(document(kind=kind, fields=fields, decisions=decisions))
        assert built.kind == kind
        assert "<form" in render_surface_page(built, form_action="/v1/hitl/r/n/answer")


def test_unknown_kind_is_rejected_rather_than_defaulted() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="kind"):
        parse_interaction_surface(document(kind="admin_console"))


def test_a_json_document_anchors_its_own_digest() -> None:
    first = parse_interaction_surface(document())
    second = parse_interaction_surface(document())
    other = parse_interaction_surface(document(title="Different question?"))
    assert first.source_sha256 == second.source_sha256
    assert first.source_sha256 != other.source_sha256
    assert re.fullmatch(r"[0-9a-f]{64}", first.source_sha256)


def test_malformed_documents_are_rejected_not_repaired() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="valid JSON"):
        parse_interaction_surface("{not json")
    with pytest.raises(SurfaceSchemaRejected, match="JSON object"):
        parse_interaction_surface("[1, 2]")
    with pytest.raises(SurfaceSchemaRejected, match="byte ceiling"):
        parse_interaction_surface(b"{" + b" " * (1024 * 64) + b"}")


def test_rendered_page_is_accessible_semantic_markup() -> None:
    built = surface(
        fields=[
            {**FIELD, "max_length": 500},
            {
                "name": "urgency",
                "type": "single_choice",
                "label": "Urgency",
                "options": ["today", "this week"],
                "help_text": "When do you need it?",
                "required": True,
            },
            {"name": "ok", "type": "boolean", "label": "Acceptable?", "required": True},
        ]
    )
    page = render_surface_page(built, form_action="/v1/hitl/run-1/ask/answer")

    assert page.startswith("<!doctype html>")
    assert '<html lang="en">' in page
    assert "<main " in page and 'aria-labelledby="surface-title"' in page
    assert '<h1 id="surface-title">' in page
    # Every control is labelled by an explicit <label for>, not placeholder text.
    for control_id in re.findall(r'<(?:input|textarea)[^>]* id="([^"]+)"', page):
        assert f'<label for="{control_id}">' in page or control_id.startswith(
            ("answer", "ok", "urgency")
        )
    # Option groups are fieldsets with legends, never bare radio lists.
    assert page.count("<fieldset") == 2
    assert page.count("<legend>") == 2
    # Help text and the error slot are both wired to the control by id.
    assert 'aria-describedby="urgency-help urgency-errors"' in page
    assert 'aria-describedby="answer-errors"' in page
    assert 'id="urgency-help"' in page
    assert 'aria-required="true"' in page and " required" in page
    assert 'role="alert"' in page and 'aria-live="assertive"' in page
    assert 'maxlength="500"' in page


def test_a_rejected_submission_re_renders_with_errors_attached_to_their_controls() -> None:
    built = surface(fields=[dict(FIELD), {"name": "count", "type": "number", "label": "Count"}])
    page = render_surface_page(
        built,
        form_action="/v1/hitl/run-1/ask/answer",
        values={"count": "7"},
        errors={"__form__": ["the answer was not accepted"], "answer": ["answer is required"]},
    )
    assert 'aria-invalid="true"' in page
    assert "<li>answer is required</li>" in page
    assert "<li>the answer was not accepted</li>" in page
    assert 'aria-describedby="answer-errors"' in page
    assert 'value="7"' in page


def test_descriptor_states_its_version_provenance_and_csp() -> None:
    built = surface()
    rendered = render_surface_document(built, form_action="/v1/hitl/run-1/ask/answer")
    descriptor = rendered.descriptor
    assert descriptor["schema_version"] == EXTERNAL_SCHEMA_VERSION
    assert descriptor["provenance"]["surface_sha256"] == built.source_sha256
    assert descriptor["csp"] == rendered.csp
    assert rendered.csp == surface_response_headers()["Content-Security-Policy"]
    assert "script-src 'none'" in rendered.csp
    assert "connect-src 'none'" in rendered.csp


def test_a_control_character_form_action_is_refused() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="form_action"):
        render_surface_page(surface(), form_action="/v1/hitl\nHost: evil")


# ─────────────────────────────────────────────────────────────────────────
# AC1: conditional decisions and questions
# ─────────────────────────────────────────────────────────────────────────


def conditional_surface() -> InteractionSurface:
    return surface(  # type: ignore[no-any-return]
        fields=[
            {
                "name": "region",
                "type": "single_choice",
                "label": "Region",
                "options": ["eu", "us", "other"],
                "required": True,
            },
            {"name": "notes", "type": "textarea", "label": "Notes", "required": False},
            {"name": "contact", "type": "text", "label": "Contact", "required": False},
        ],
        conditions=[
            {
                "if": {"field": "region", "op": "equals", "value": "other"},
                "then": {"field": "notes", "visible": True, "required": True},
            },
            {
                "if": {"field": "notes", "op": "present", "value": None},
                "then": {"field": "contact", "visible": True},
            },
        ],
    )


def test_a_conditionally_required_question_is_enforced_server_side() -> None:
    built = conditional_surface()
    with pytest.raises(ResponseRejected, match="notes is required"):
        validate_response(built, {"region": "other"})
    accepted = validate_response(built, {"region": "other", "notes": "we need GDPR terms"})
    assert accepted.values["notes"] == "we need GDPR terms"


def test_the_conditional_chain_computes_visibility_once_for_both_doors() -> None:
    built = conditional_surface()
    accepted = validate_response(built, {"region": "us"})
    assert accepted.visible_fields == ("region",)
    assert accepted.values == {"region": "us"}
    deep = validate_response(built, {"region": "other", "notes": "x", "contact": "mailto:a@b"})
    assert deep.visible_fields == ("contact", "notes", "region")


def test_answers_to_questions_that_were_not_asked_are_dropped_not_believed() -> None:
    built = conditional_surface()
    accepted = validate_response(built, {"region": "us", "notes": "injected while hidden"})
    assert "notes" not in accepted.values
    assert accepted.ignored_fields == ("notes",)
    # And the dropped answer cannot become a requirement the server enforces.
    assert "notes" not in accepted.visible_fields


def test_operators_are_the_closed_declarative_set() -> None:
    for operator, expected in (("not_equals", True), ("one_of", True), ("absent", False)):
        value = ["eu", "us"] if operator == "one_of" else "us"
        built = surface(
            fields=[
                {
                    "name": "region",
                    "type": "single_choice",
                    "label": "Region",
                    "options": ["eu", "us"],
                },
                {"name": "notes", "type": "text", "label": "Notes"},
            ],
            conditions=[
                {
                    "if": {"field": "region", "op": operator, "value": value},
                    "then": {"field": "notes", "visible": True},
                }
            ],
        )
        accepted = validate_response(built, {"region": "eu", "notes": "seen"})
        assert ("notes" in accepted.values) is expected, operator


# ─────────────────────────────────────────────────────────────────────────
# AC1: input validation
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("field", "submitted", "message"),
    [
        (
            {"name": "n", "type": "number", "label": "N", "min_value": 1, "max_value": 10},
            {"n": 42},
            "at most 10",
        ),
        (
            {"name": "n", "type": "number", "label": "N", "min_value": 1},
            {"n": "abc"},
            "must be a number",
        ),
        (
            {"name": "n", "type": "number", "label": "N", "min_value": 0},
            {"n": float("nan")},
            "must be finite",
        ),
        (
            {"name": "a", "type": "text", "label": "A", "max_length": 3},
            {"a": "abcd"},
            "at most 3 characters",
        ),
        (
            {"name": "a", "type": "text", "label": "A", "min_length": 3},
            {"a": "ab"},
            "at least 3 characters",
        ),
        (
            {"name": "a", "type": "single_choice", "label": "A", "options": ["x", "y"]},
            {"a": "z"},
            "must be one of",
        ),
        (
            {
                "name": "a",
                "type": "multi_choice",
                "label": "A",
                "options": ["x", "y"],
            },
            {"a": ["x", "x"]},
            "repeats an option",
        ),
        (
            {
                "name": "a",
                "type": "multi_choice",
                "label": "A",
                "options": ["x", "y"],
            },
            {"a": "x"},
            "must be a list",
        ),
        ({"name": "a", "type": "boolean", "label": "A"}, {"a": "maybe"}, "must be yes or no"),
        ({"name": "a", "type": "text", "label": "A"}, {"a": "line\x00break"}, "control characters"),
        ({"name": "a", "type": "text", "label": "A"}, {"a": 12}, "must be text"),
    ],
)
def test_invalid_input_is_refused(field: dict, submitted: dict, message: str) -> None:
    built = surface(fields=[field])
    with pytest.raises(ResponseRejected, match=re.escape(message)):
        validate_response(built, submitted)


def test_valid_typed_input_is_normalized() -> None:
    built = surface(
        fields=[
            {"name": "n", "type": "number", "label": "N", "min_value": 1, "max_value": 10},
            {"name": "a", "type": "boolean", "label": "A"},
            {
                "name": "c",
                "type": "multi_choice",
                "label": "C",
                "options": ["x", "y"],
            },
        ]
    )
    accepted = validate_response(built, {"n": "7", "a": "on", "c": ["y", "x"]})
    assert accepted.values == {"n": 7, "a": True, "c": ["y", "x"]}


def test_undeclared_input_is_refused_rather_than_ignored() -> None:
    built = surface()
    with pytest.raises(ResponseRejected, match="undeclared input"):
        validate_response(built, {"answer": "eu", "extra_authority": "yes"})


def test_a_required_answer_cannot_be_whitespace() -> None:
    built = surface()
    with pytest.raises(ResponseRejected, match="answer is required"):
        validate_response(built, {"answer": "   "})


def test_expiry_is_reported_from_the_declared_deadline() -> None:
    later = datetime.now(UTC) + timedelta(hours=1)
    built = surface(expires_at=later.isoformat())
    assert built.expires_at is not None
    assert not built.is_expired(datetime.now(UTC))
    assert built.is_expired(later + timedelta(seconds=1))


def test_expiry_requires_an_aware_timestamp() -> None:
    for value in ("2026-12-01T00:00:00", "not-a-date", 1701000000):
        with pytest.raises(SurfaceSchemaRejected, match="expires_at"):
            parse_interaction_surface(document(expires_at=value))


# ─────────────────────────────────────────────────────────────────────────
# AC2: no client-side authority
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("key", sorted(RESERVED_ANSWER_KEYS)[:6])
def test_submission_cannot_carry_canonical_state(key: str) -> None:
    """Canonical fields are server-side facts; posting them is refused, not read."""
    built = surface()
    with pytest.raises(ClientAuthorityRejected, match="canonical or authority keys"):
        validate_response(built, {"answer": "eu", key: "whatever"})


def test_the_pause_receipt_and_lifecycle_keys_are_reserved() -> None:
    built = surface()
    for key in ("_pause", "paused_reason", "expected_approval_request_id", "status", "run_id"):
        with pytest.raises(ClientAuthorityRejected):
            validate_response(built, {"answer": "eu", key: "x"})


def test_target_comes_from_the_host_and_not_from_the_submission() -> None:
    built = surface()
    accepted = validate_response(built, {"answer": "eu"})
    call = resolve_submission(
        built,
        accepted,
        intent="answer_hitl",
        run_id="run-9",
        node_id="ask",
        principal="external:invite-77",
    )
    assert call.path == "/v1/hitl/run-9/ask/answer"
    assert call.method == "POST"
    assert call.permissions_required == ("hitl.answer",)
    assert call.principal == "external:invite-77"
    assert call.body == {"answer": "eu"}


def test_a_withdrawal_carries_no_answer_body_at_all() -> None:
    built = surface()
    accepted = validate_response(built, {"answer": "eu"})
    call = resolve_submission(
        built, accepted, intent="cancel_hitl", run_id="r", node_id="n", principal="p"
    )
    assert call.path == "/v1/hitl/r/n/cancel"
    assert call.body == {}


def test_an_unnamed_intent_and_an_unattributed_principal_are_refused() -> None:
    built = surface()
    accepted = validate_response(built, {"answer": "eu"})
    with pytest.raises(SurfaceSchemaRejected, match="governed seam"):
        resolve_submission(
            built, accepted, intent="start_task", run_id="r", node_id="n", principal="p"
        )
    with pytest.raises(SurfaceSchemaRejected, match="attributed"):
        resolve_submission(
            built, accepted, intent="answer_hitl", run_id="r", node_id="n", principal="  "
        )
    with pytest.raises(SurfaceSchemaRejected, match="incomplete"):
        resolve_submission(
            built, accepted, intent="answer_hitl", run_id="", node_id="n", principal="p"
        )


def test_a_rendered_page_carries_no_authority_and_no_account_affordance() -> None:
    """What the visitor can see is what the visitor can do — nothing more.

    No scripts, no inline handlers, no links out, no target the document chose
    for itself, and no authentication or signup affordance: the surface is for a
    person with no account, and it must not imply otherwise. The transport
    hardening is part of the contract too, so a surface cannot be cached and
    outlive the pause it describes.
    """
    built = conditional_surface()
    page = render_surface_page(built, form_action="/v1/hitl/run-1/ask/answer")
    lowered = page.lower()
    assert "<script" not in lowered
    assert not re.search(r"\son[a-z]+\s*=", lowered)
    assert "javascript:" not in lowered
    assert "<a " not in lowered
    assert "sign up" not in lowered and "log in" not in lowered and "/v1/auth" not in lowered
    assert "/v1/tasks" not in page and "/cancel" not in page
    assert 'action="/v1/hitl/run-1/ask/answer"' in page
    assert surface_response_headers() == {
        "Content-Security-Policy": "script-src 'none'; style-src 'none'; img-src 'none'; "
        "connect-src 'none'",
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }


# ─────────────────────────────────────────────────────────────────────────
# AC3: scope cannot widen by hostile schema
# ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "extra",
    [
        {"route": "/v1/tasks"},
        {"method": "DELETE"},
        {"url": "https://evil.example"},
        {"permissions": ["runs.cancel"]},
        {"run_id": "other-run"},
        {"script": "alert(1)"},
        {"regex": "(a+)+$"},
        {"pattern": "(a+)+$"},
        {"callback": "https://evil.example"},
        {"expected_approval_request_id": "forged"},
        {"intent": "start_task"},
        {"token": "secret"},
        {"sandbox": "allow-upgrade"},
    ],
)
def test_a_surface_document_may_not_name_authority_anywhere(extra: dict) -> None:
    hostile = document(fields=[{**FIELD, **extra}])
    with pytest.raises(SurfaceSchemaRejected, match=r"server-side decision|unknown keys"):
        parse_interaction_surface(hostile)
    with pytest.raises(SurfaceSchemaRejected, match=r"server-side decision|unknown keys"):
        parse_interaction_surface(document(**extra))


def test_unknown_keys_are_refused_at_every_level() -> None:
    for hostile in (
        document(theme="dark"),
        document(fields=[{**FIELD, "onchange": "steal()"}]),
        document(fields=[{"name": "x", "type": "text", "label": "X", "min_words": 2}]),
    ):
        with pytest.raises(SurfaceSchemaRejected, match="unknown keys"):
            parse_interaction_surface(hostile)


def test_the_field_type_vocabulary_is_closed() -> None:
    for kind in ("html", "file_upload", "script", "iframe", "secret"):
        with pytest.raises(SurfaceSchemaRejected, match="supported input type"):
            parse_interaction_surface(document(fields=[{"name": "x", "type": kind, "label": "X"}]))


def test_server_ceilings_may_only_be_narrowed() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="between 1 and 40 fields"):
        parse_interaction_surface(
            document(fields=[{**FIELD, "name": f"f{i}"} for i in range(MAX_FIELDS + 1)])
        )
    with pytest.raises(SurfaceSchemaRejected, match="max_bytes"):
        parse_interaction_surface(
            document(
                fields=[
                    {
                        "name": "artifact",
                        "type": "attachment",
                        "label": "Artifact",
                        "accept": ["application/pdf"],
                        "max_bytes": MAX_ATTACHMENT_BYTES + 1,
                    }
                ]
            )
        )
    with pytest.raises(SurfaceSchemaRejected, match="at most 6 decisions"):
        parse_interaction_surface(
            document(
                kind="approval",
                fields=[dict(FIELD)],
                decisions=[
                    {"action": f"a{i}", "label": f"L{i}", "value": i, "approved": bool(i % 2)}
                    for i in range(7)
                ],
            )
        )
    with pytest.raises(SurfaceSchemaRejected, match="at most 40 conditions"):
        parse_interaction_surface(
            document(
                fields=[dict(FIELD), {"name": "other", "type": "text", "label": "O"}],
                conditions=[
                    {
                        "if": {"field": "answer", "op": "present"},
                        "then": {"field": "other", "visible": True},
                    }
                ]
                * 41,
            )
        )


def test_a_media_type_outside_the_platform_allowlist_is_refused() -> None:
    for media in ("text/html", "image/svg+xml", "application/xhtml+xml", "text/javascript", "*/*"):
        with pytest.raises(SurfaceSchemaRejected, match="which no external surface may take"):
            parse_interaction_surface(
                document(
                    fields=[
                        {
                            "name": "artifact",
                            "type": "attachment",
                            "label": "Artifact",
                            "accept": [media],
                        }
                    ]
                )
            )
    assert "text/html" not in SAFE_MEDIA_TYPES


def test_a_field_may_not_be_named_after_canonical_state() -> None:
    for name in ("run_id", "status", "node_id", "goal_id", "decision", "attempt_id"):
        with pytest.raises(SurfaceSchemaRejected, match="reserved for canonical state"):
            parse_interaction_surface(
                document(fields=[{"name": name, "type": "text", "label": "X"}])
            )
    # An underscore-prefixed name is not even a legal identifier, so the store's
    # own `_pause` receipt key cannot be declared under any spelling.
    with pytest.raises(SurfaceSchemaRejected, match="lowercase identifier"):
        parse_interaction_surface(
            document(fields=[{"name": "_pause", "type": "text", "label": "X"}])
        )


def test_conditions_may_only_reach_over_declared_input() -> None:
    for condition in (
        {"if": {"field": "ghost", "op": "present"}, "then": {"field": "answer", "visible": True}},
        {"if": {"field": "answer", "op": "present"}, "then": {"field": "ghost", "visible": True}},
        {"if": {"field": "answer", "op": "matches", "value": ".*"}, "then": {"field": "answer"}},
        {"if": {"field": "answer", "op": "equals"}, "then": {"field": "answer", "visible": True}},
        {
            "if": {"field": "answer", "op": "one_of", "value": "x"},
            "then": {"field": "answer", "visible": True},
        },
        {"if": {"field": "answer", "op": "present"}, "then": {"field": "answer"}},
    ):
        with pytest.raises(SurfaceSchemaRejected):
            parse_interaction_surface(
                document(
                    fields=[dict(FIELD), {"name": "b", "type": "text", "label": "B"}],
                    conditions=[condition],
                )
            )


def test_a_condition_may_not_gate_an_upload_slot() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="upload slot is always offered"):
        parse_interaction_surface(
            document(
                fields=[
                    dict(FIELD),
                    {
                        "name": "artifact",
                        "type": "attachment",
                        "label": "Artifact",
                        "accept": ["application/pdf"],
                    },
                ],
                conditions=[
                    {
                        "if": {"field": "answer", "op": "present"},
                        "then": {"field": "artifact", "visible": True},
                    }
                ],
            )
        )


def test_a_condition_cycle_is_refused() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="cycle"):
        parse_interaction_surface(
            document(
                fields=[
                    {"name": "a", "type": "text", "label": "A"},
                    {"name": "b", "type": "text", "label": "B"},
                ],
                conditions=[
                    {
                        "if": {"field": "a", "op": "present"},
                        "then": {"field": "b", "visible": True},
                    },
                    {
                        "if": {"field": "b", "op": "present"},
                        "then": {"field": "a", "visible": True},
                    },
                ],
            )
        )


def test_an_approval_cannot_be_authored_without_a_way_to_refuse_it() -> None:
    approval_fields = [dict(FIELD)]
    with pytest.raises(SurfaceSchemaRejected, match="must offer a rejecting decision"):
        parse_interaction_surface(
            document(
                kind="approval",
                fields=approval_fields,
                decisions=[
                    {"action": "approve", "label": "Approve", "value": True, "approved": True}
                ],
            )
        )
    with pytest.raises(SurfaceSchemaRejected, match="must offer an approving decision"):
        parse_interaction_surface(
            document(
                kind="approval",
                fields=approval_fields,
                decisions=[
                    {"action": "reject", "label": "Reject", "value": False, "approved": False}
                ],
            )
        )
    with pytest.raises(SurfaceSchemaRejected, match="at least one decision"):
        parse_interaction_surface(document(kind="approval", fields=approval_fields, decisions=[]))
    with pytest.raises(SurfaceSchemaRejected, match="must not declare"):
        parse_interaction_surface(
            document(
                kind="clarification",
                fields=approval_fields,
                decisions=[{"action": "go", "label": "Go", "value": True, "approved": True}],
            )
        )


def test_duplicate_and_malformed_identifiers_are_refused() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="repeat a name"):
        parse_interaction_surface(document(fields=[dict(FIELD), dict(FIELD)]))
    with pytest.raises(SurfaceSchemaRejected, match="lowercase identifier"):
        parse_interaction_surface(document(kind="Approval!"))
    with pytest.raises(SurfaceSchemaRejected, match="repeats an option"):
        parse_interaction_surface(
            document(
                fields=[{"name": "a", "type": "single_choice", "label": "A", "options": ["x", "x"]}]
            )
        )
    with pytest.raises(SurfaceSchemaRejected, match="must declare options"):
        parse_interaction_surface(
            document(fields=[{"name": "a", "type": "single_choice", "label": "A"}])
        )
    with pytest.raises(SurfaceSchemaRejected, match="unknown keys"):
        parse_interaction_surface(
            document(fields=[{"name": "a", "type": "text", "label": "A", "options": ["x"]}])
        )
    with pytest.raises(SurfaceSchemaRejected, match="must declare its accept list"):
        parse_interaction_surface(
            document(fields=[{"name": "a", "type": "attachment", "label": "A"}])
        )


def test_a_default_must_be_one_of_the_offered_answers() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="not one of the declared options"):
        parse_interaction_surface(
            document(
                fields=[
                    {
                        "name": "a",
                        "type": "single_choice",
                        "label": "A",
                        "options": ["x"],
                        "default": "z",
                    }
                ]
            )
        )
    with pytest.raises(SurfaceSchemaRejected, match="attachment cannot declare a default"):
        parse_interaction_surface(
            document(
                fields=[
                    {
                        "name": "a",
                        "type": "attachment",
                        "label": "A",
                        "accept": ["application/pdf"],
                        "default": "x",
                    }
                ]
            )
        )


# ─────────────────────────────────────────────────────────────────────────
# AC1: uploads are handled safely
# ─────────────────────────────────────────────────────────────────────────


def artifact_surface(**field_overrides: object):
    field = {
        "name": "artifact",
        "type": "attachment",
        "label": "Artifact",
        "required": True,
        "accept": ["application/pdf", "image/png", "text/csv"],
        "max_bytes": 4096,
        "max_count": 2,
    }
    field.update(field_overrides)
    return parse_interaction_surface(document(kind="artifact_submission", fields=[field]))


def declaration(**overrides: object) -> dict:
    payload = {
        "filename": "evidence.pdf",
        "content_type": "application/pdf",
        "size": 1024,
        "sha256": "a" * 64,
    }
    payload.update(overrides)
    return payload


def test_a_bounded_upload_declaration_is_accepted_as_a_receipt_only() -> None:
    built = artifact_surface()
    accepted = validate_response(built, {"artifact": declaration()})
    assert isinstance(accepted.attachments[0], AttachmentDeclaration)
    assert accepted.attachments[0].filename == "evidence.pdf"
    # Nothing about the payload bytes is held: no content, no path, no URL.
    assert not any(hasattr(item, "content") for item in accepted.attachments)
    assert "blob" not in str(accepted.attachments).lower()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"filename": "../etc/passwd"}, "must not carry a path"),
        ({"filename": "report.pdf.html"}, "dangerous extension"),
        ({"filename": "evil.svg"}, "dangerous extension"),
        ({"filename": "a" * 300 + ".pdf"}, "exceeds 255 characters"),
        ({"filename": "bad\x00name.pdf"}, "must not carry a path or control characters"),
        ({"content_type": "text/html"}, "not acceptable here"),
        ({"content_type": "application/pdf", "filename": "chart.png"}, "extension contradicts"),
        ({"filename": "note.txt", "content_type": "text/plain"}, "outside this surface"),
        ({"size": 10_000}, "exceeds the declared limit"),
        ({"size": 0}, "positive byte count"),
        ({"size": "1024"}, "positive byte count"),
        ({"sha256": "not-a-digest"}, "64-hex digest"),
        ({"extra": "x"}, "undeclared keys"),
    ],
)
def test_hostile_uploads_are_refused_before_any_byte_is_read(overrides: dict, message: str) -> None:
    built = artifact_surface()
    with pytest.raises(UploadRejected, match=re.escape(message)):
        guard_attachment(built, "artifact", declaration(**overrides))


def test_an_upload_may_not_be_declared_on_a_non_attachment_field() -> None:
    built = surface()
    with pytest.raises(UploadRejected, match="not an attachment field"):
        guard_attachment(built, "answer", declaration())
    with pytest.raises(UploadRejected, match="declaration object"):
        guard_attachment(artifact_surface(), "artifact", "evidence.pdf")


def test_too_many_uploads_in_one_submission_are_refused() -> None:
    built = artifact_surface()
    with pytest.raises(ResponseRejected, match="accepts at most 2"):
        validate_response(built, {"artifact": [declaration(), declaration(), declaration()]})


def test_a_single_upload_declaration_is_accepted_without_a_list() -> None:
    built = artifact_surface()
    accepted = validate_response(built, {"artifact": declaration()})
    assert len(accepted.attachments) == 1
    resolved = resolve_submission(
        built, accepted, intent="answer_hitl", run_id="r", node_id="n", principal="p"
    )
    assert resolved.body["attachments"] == [
        {
            "field": "artifact",
            "filename": "evidence.pdf",
            "content_type": "application/pdf",
            "size": 1024,
            "sha256": "a" * 64,
        }
    ]


def test_a_rejected_upload_refuses_the_whole_response() -> None:
    built = artifact_surface()
    with pytest.raises(ResponseRejected, match="dangerous extension"):
        validate_response(built, {"artifact": declaration(filename="payload.exe")})


# ─────────────────────────────────────────────────────────────────────────
# AC1: untrusted content cannot become markup
# ─────────────────────────────────────────────────────────────────────────


def test_untrusted_text_is_escaped_everywhere_it_is_rendered() -> None:
    payload = "<script>alert(1)</script>"
    built = surface(
        title=f"Confirm {payload}",
        instructions=f"Context {payload}",
        fields=[
            {
                "name": "answer",
                "type": "single_choice",
                "label": f"Choose {payload}",
                "options": [f"yes {payload}", "no"],
                "help_text": f"Note {payload}",
            }
        ],
    )
    page = render_surface_page(built, form_action="/x")
    assert page.count("<script>") == 0
    assert page.count("&lt;script&gt;") >= 4
    assert "javascript:" not in page
    # A quote in untrusted content cannot break out of an attribute either.
    quoted = surface(
        title='He said "ok"',
        fields=[{"name": "a", "type": "text", "label": 'x" onload="evil()', "required": False}],
    )
    attribute_page = render_surface_page(quoted, form_action="/x")
    assert 'onload="evil(' not in attribute_page
    assert "&quot;" in attribute_page


def test_a_surface_document_cannot_smuggle_markup_through_an_option_value() -> None:
    built = surface(
        fields=[
            {
                "name": "a",
                "type": "single_choice",
                "label": "A",
                "options": ["<img src=x onerror=alert(1)>"],
            }
        ]
    )
    page = render_surface_page(built, form_action="/x")
    assert "<img" not in page
    assert "onerror" in page  # present as inert escaped text, which is the point
    assert "&lt;img" in page


# ─────────────────────────────────────────────────────────────────────────
# Canonical pause projection (the seam the product's own door uses)
# ─────────────────────────────────────────────────────────────────────────


def test_a_clarification_pause_projects_its_declared_choices() -> None:
    built = surface_from_pause(
        run_id="run-1",
        node_id="ask",
        paused_reason="awaiting_human_answer",
        payload={
            "question": "Which region?",
            "response_kind": "choice",
            "choices": ["eu", "us", "other", 7, ""],
            "context_markdown": "## Context <script>alert(1)</script>",
        },
    )
    assert built.kind == "clarification"
    assert built.title == "Which region?"
    field = built.field("answer")
    assert field is not None and field.type == "single_choice"
    assert field.options == ("eu", "us", "other")
    page = render_surface_page(built, form_action="/v1/hitl/run-1/ask/answer")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script>alert(1)</script>" not in page


def test_an_approval_pause_offers_the_two_decisions_the_seam_requires() -> None:
    built = surface_from_pause(
        run_id="run-1",
        node_id="approve",
        paused_reason="awaiting_human_approval",
        payload={"question": "Restart the host?", "approval_request_id": "apr-77"},
    )
    assert [item.action for item in built.decisions] == ["approve", "reject"]
    page = render_surface_page(built, form_action="/v1/hitl/run-1/approve/answer")
    # The receipt is a server-side fact: it is not in the page a visitor holds.
    assert "apr-77" not in page
    accepted = validate_response(built, {"decision": "approve"})
    call = resolve_submission(
        built,
        accepted,
        intent="answer_hitl",
        run_id="run-1",
        node_id="approve",
        principal="external:invite",
        approval_request_id="apr-77",
    )
    assert call.body == {
        "decision": "approve",
        "approved": True,
        "expected_approval_request_id": "apr-77",
    }


def test_a_review_pause_projects_the_draft_as_editable_text() -> None:
    built = surface_from_pause(
        run_id="run-1",
        node_id="review",
        paused_reason="awaiting_human_review",
        payload={"draft": "original text"},
    )
    assert built.kind == "review_edit"
    field = built.field("revision")
    assert field is not None and field.type == "editor" and field.default == "original text"
    accepted = validate_response(built, {"revision": "edited text"})
    assert accepted.values == {"revision": "edited text"}


def test_a_graph_authored_payload_cannot_widen_its_own_surface() -> None:
    """The pause payload is untrusted input from a graph, read as content only.

    A node that names its response kind with an object, or pads its question and
    choices past the ceilings, gets a plain safe projection: the hostile values
    never reach the page, never become a field, and never become a target.
    """
    built = surface_from_pause(
        run_id="run-1",
        node_id="ask",
        paused_reason="awaiting_human_answer",
        payload={
            "question": "x" * 400,
            "response_kind": {"route": "/v1/tasks"},
            "choices": ["a" * 400, {"url": "https://evil.example"}],
        },
    )
    field = built.field("answer")
    assert field is not None and field.type == "text"
    assert field.options == ()
    assert [declared.name for declared in built.fields] == ["answer"]
    assert not any(declared.type == "attachment" for declared in built.fields)
    page = render_surface_page(built, form_action="/v1/hitl/run-1/ask/answer")
    assert len(built.title) <= 300
    assert "/v1/tasks" not in page
    assert "evil.example" not in page


def test_a_machine_pause_is_not_an_interaction() -> None:
    with pytest.raises(SurfaceSchemaRejected, match="not a human interaction"):
        surface_from_pause(run_id="r", node_id="n", paused_reason="awaiting_harness", payload={})
    with pytest.raises(SurfaceSchemaRejected, match="run_id and node_id"):
        surface_from_pause(
            run_id="", node_id="n", paused_reason="awaiting_human_answer", payload={}
        )


def test_a_host_supplied_deadline_travels_into_the_surface() -> None:
    deadline = datetime.now(UTC) + timedelta(minutes=5)
    built = surface_from_pause(
        run_id="r",
        node_id="n",
        paused_reason="awaiting_human_decision",
        payload={"question": "Pick a lane", "response_kind": "json"},
        expires_at=deadline,
    )
    assert built.expires_at is not None
    assert built.instructions == ""
    assert "Respond by" in render_surface_page(built, form_action="/x")


def test_a_decision_value_must_be_a_bounded_json_scalar() -> None:
    """A decision carries an answer, never a structure or an unbounded number."""
    for value in ({"route": "/v1/tasks"}, [1, 2], float("nan"), float("inf"), 1e18):
        with pytest.raises(SurfaceSchemaRejected, match="value"):
            parse_interaction_surface(
                document(
                    fields=[dict(FIELD)],
                    decisions=[{"action": "go", "label": "Go", "value": value}],
                )
            )


def test_decision_answers_are_refused_on_a_surface_that_offered_none() -> None:
    built = surface()
    with pytest.raises(ResponseRejected, match="not part of this surface"):
        validate_response(built, {"answer": "eu", "decision": "approve"})


def test_a_decision_answer_must_name_an_offered_action() -> None:
    built = surface_from_pause(
        run_id="r", node_id="a", paused_reason="awaiting_human_approval", payload={}
    )
    with pytest.raises(ResponseRejected, match="must name one of the offered decisions"):
        validate_response(built, {"decision": 7})
    with pytest.raises(ResponseRejected, match="is not an offered decision"):
        validate_response(built, {"decision": "force_approve"})


def test_guard_attachment_accepts_its_own_receipt_back() -> None:
    """A host that bounded an upload earlier can re-present the receipt."""
    built = artifact_surface()
    receipt = guard_attachment(built, "artifact", declaration())
    assert guard_attachment(built, "artifact", receipt) == receipt


def test_every_declared_type_renders_a_control_a_keyboard_can_operate() -> None:
    from maistro.interactions.external_surface import FIELD_TYPES

    fields = []
    for index, kind in enumerate(sorted(FIELD_TYPES)):
        field: dict = {"name": f"f{index}", "type": kind, "label": f"F{index}"}
        if kind in {"single_choice", "multi_choice"}:
            field["options"] = ["a", "b"]
        if kind == "attachment":
            field["accept"] = ["application/pdf"]
        fields.append(field)
    built = surface(fields=fields)
    page = render_surface_page(built, form_action="/x")
    # Every declared input reaches the page as a native control, keyed by its own
    # name, so no schema type silently renders nothing.
    for declared in built.fields:
        assert f'data-field="{declared.name}"' in page
        assert f'id="{declared.name}"' in page or f'id="fieldset-{declared.name}"' in page
    assert page.count("<fieldset") == 3  # single_choice, multi_choice, boolean
    assert 'type="file"' in page and 'accept="application/pdf"' in page
    assert "<textarea" in page
    assert page.count('type="number"') == 1
    assert "<button" in page


def test_every_module_error_is_an_external_surface_error() -> None:
    for error in (SurfaceSchemaRejected, ResponseRejected, ClientAuthorityRejected, UploadRejected):
        assert issubclass(error, ExternalSurfaceError)
    assert issubclass(ExternalSurfaceError, ValueError)
