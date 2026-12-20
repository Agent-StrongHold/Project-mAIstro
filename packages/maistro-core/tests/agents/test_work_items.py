"""Work item draft flow tests."""

from __future__ import annotations

import inspect

import pytest

from maistro.agents.program_context import ProgramContext, apply_interview_answer
from maistro.agents.work_items import (
    ClarifyingQuestion,
    WorkItemDraft,
    WorkItemFields,
    _build_jira_preview,
    _guess_project_key,
    _questions_for,
    _stub_create_work_item,
    apply_clarifying_answers,
    confirm_post_stub,
    suggest_work_item,
    update_draft_fields,
)


def _complete_ctx() -> ProgramContext:
    ctx = ProgramContext.empty("u1")
    for answer in ("Prog", "Goal A", "Jira", "Dep", "Lead"):
        ctx = apply_interview_answer(ctx, answer)
    return ctx


def test_suggest_starts_clarifying() -> None:
    draft = suggest_work_item("u1", "initiative", _complete_ctx(), reason="test")
    assert draft.status in ("clarifying", "ready")
    assert draft.capability == "create_initiative"
    assert len(draft.clarifying_questions) >= 2


def test_clarify_then_ready() -> None:
    draft = suggest_work_item("u1", "epic", _complete_ctx(), parent_key="PM-1")
    answers = {
        "summary": "Epic title",
        "description": "Epic body",
        "parent_key": "PM-100",
    }
    updated = apply_clarifying_answers(draft, answers)
    assert updated.status == "ready"
    assert updated.fields.summary == "Epic title"
    assert updated.fields.parent_key == "PM-100"


def test_confirm_requires_ready() -> None:
    draft = suggest_work_item("u1", "subtask", _complete_ctx())
    with pytest.raises(ValueError, match="clarifying"):
        confirm_post_stub(draft)


def test_confirm_posts_stub() -> None:
    draft = suggest_work_item("u1", "dev_task", _complete_ctx(), parent_key="PM-2")
    draft = apply_clarifying_answers(
        draft,
        {"summary": "Task", "description": "Do thing", "parent_key": "PM-2"},
    )
    draft = update_draft_fields(draft, {"summary": "Task", "description": "Do thing"})
    if draft.status != "ready":
        draft = draft.model_copy(update={"status": "ready"})
    posted, result = confirm_post_stub(draft)
    assert posted.status == "posted"
    assert posted.posted_issue_key
    assert result.get("issue_key")


def test_work_items_mutation_contracts() -> None:
    """Exact contracts for clarifying questions, suggestion defaults, answers, preview, and stub keys."""
    assert ClarifyingQuestion(id="q", question="?").required is True
    assert (
        inspect.signature(suggest_work_item).parameters["reason"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # _questions_for: initiative (goal_alignment optional), user_story/dev_task (acceptance optional), epic (neither), no program_name
    ctx_named = ProgramContext(
        user_id="u1",
        program_name="Alpha Beta Gamma Delta",
        summary="",
        goals=["G1 " + "x" * 100, "G2"],
        tools=[],
    )
    ctx_unnamed = ProgramContext(user_id="u1", program_name="", summary="", goals=[], tools=[])

    q_init = _questions_for("".join(["init", "iative"]), ctx_named)  # type: ignore[arg-type]
    assert [(q.id, q.required) for q in q_init] == [
        ("summary", True),
        ("description", True),
        ("project_key", True),
        ("goal_alignment", False),
    ]
    assert "'Alpha Beta Gamma Delta'" in q_init[-1].question
    q_init_unnamed = _questions_for("initiative", ctx_unnamed)
    assert "'the program'" in q_init_unnamed[-1].question

    q_epic = _questions_for("epic", ctx_named)
    assert [(q.id, q.required) for q in q_epic] == [
        ("summary", True),
        ("description", True),
        ("parent_key", True),
    ]
    q_story = _questions_for("user_story", ctx_named)
    assert [(q.id, q.required) for q in q_story] == [
        ("summary", True),
        ("description", True),
        ("parent_key", True),
        ("acceptance", False),
    ]
    q_dev = _questions_for("dev_task", ctx_named)
    assert q_dev[-1].id == "acceptance" and q_dev[-1].required is False

    # suggest_work_item: initiative summary/description, hint vs goals[:80], id len=12, reason default, unanswered status
    init_draft = suggest_work_item("u1", "".join(["init", "iative"]), ctx_named)  # type: ignore[arg-type]
    assert init_draft.fields.summary == "Alpha Beta Gamma Delta"
    assert init_draft.fields.description == ctx_named.goals[0]
    assert len(init_draft.id) == 12
    assert init_draft.status == "clarifying"
    assert init_draft.suggestion_reason == "Suggested Initiative from program context"

    init_with_hint = suggest_work_item(
        "u1", "initiative", ctx_named, hint="My Hint", reason="Custom"
    )
    assert init_with_hint.fields.summary == "My Hint"
    assert init_with_hint.suggestion_reason == "Custom"

    ctx_with_summary = ctx_named.model_copy(update={"summary": "Program Summary", "goals": []})
    init_sum = suggest_work_item("u1", "initiative", ctx_with_summary)
    assert init_sum.fields.description == "Program Summary"
    init_empty_desc = suggest_work_item(
        "u1", "initiative", ctx_named.model_copy(update={"summary": "", "goals": []})
    )
    assert init_empty_desc.fields.description == ""

    # Non-initiative with program_name does NOT use program_name as summary (kills L143 or / != / > / >= / < / <=)
    epic_draft = suggest_work_item("u1", "epic", ctx_named)
    assert epic_draft.fields.summary == f"Epic: {ctx_named.goals[0][:80]}"
    assert len(epic_draft.fields.summary) == len("Epic: ") + 80
    story_draft = suggest_work_item("u1", "user_story", ctx_named)
    assert story_draft.fields.summary == f"User Story: {ctx_named.goals[0][:80]}"

    # apply_clarifying_answers: non-interned IDs, empty answer ignored, unknown/borderline IDs don't cross-match, goal_alignment only fills empty description, acceptance appends
    non_interned_qs = [
        ClarifyingQuestion(id="".join(["sum", "mary"]), question="s", required=True),
        ClarifyingQuestion(id="".join(["desc", "ription"]), question="d", required=True),
        ClarifyingQuestion(id="".join(["parent", "_key"]), question="pk", required=True),
        ClarifyingQuestion(id="".join(["project", "_key"]), question="prk", required=True),
        ClarifyingQuestion(id="".join(["goal", "_alignment"]), question="ga", required=False),
        ClarifyingQuestion(id="".join(["accep", "tance"]), question="ac", required=False),
        ClarifyingQuestion(id="aaa_before", question="a", required=False),
        ClarifyingQuestion(id="zzz_after", question="z", required=False),
    ]
    d0 = WorkItemDraft(
        id="d0",
        user_id="u1",
        work_type="user_story",
        agent_id="a",
        capability="c",
        clarifying_questions=non_interned_qs,
        fields=WorkItemFields(
            summary="old-sum", description="", parent_key="OLD-P", project_key="OLD"
        ),
    )
    d1 = apply_clarifying_answers(
        d0,
        {
            "summary": "New Sum",
            "description": "",
            "parent_key": "par-1",
            "project_key": "prj",
            "goal_alignment": "Align Goal",
            "acceptance": "Given/When",
            "aaa_before": "SHOULD_NOT_WRITE",
            "zzz_after": "SHOULD_NOT_WRITE",
        },
    )
    assert d1.fields.summary == "New Sum"
    assert d1.fields.parent_key == "PAR-1"
    assert d1.fields.project_key == "PRJ"
    assert d1.fields.description == "Align Goal\n\nAcceptance:\nGiven/When"
    assert d1.status == "clarifying"  # description is required and still empty

    # Empty answers do NOT clobber existing fields; goal_alignment does NOT overwrite non-empty description
    d2_empty = apply_clarifying_answers(
        d1,
        {
            "summary": "",
            "description": "Explicit Desc",
            "parent_key": "",
            "project_key": "",
            "goal_alignment": "IGNORED_GOAL",
            "acceptance": "",
        },
    )
    assert d2_empty.fields.summary == "New Sum"
    assert d2_empty.fields.parent_key == "PAR-1"
    assert d2_empty.fields.project_key == "PRJ"
    assert d2_empty.fields.description == "Explicit Desc"
    assert d2_empty.status == "clarifying"

    d2 = apply_clarifying_answers(
        d1, {"description": "Explicit Desc", "goal_alignment": "IGNORED_GOAL"}
    )
    assert d2.fields.description == "Explicit Desc\n\nAcceptance:\nGiven/When"
    assert d2.status == "ready"

    # update_draft_fields ignores None values (L208 is not None vs is None)
    d3 = update_draft_fields(d2, {"summary": "Updated", "parent_key": None})
    assert d3.fields.summary == "Updated"
    assert d3.fields.parent_key == "PAR-1"

    # _stub_create_work_item exact seq formula + project default "PM" (L224, L226)
    expected_seq = abs(hash("Hello")) % 900 + 100
    res_stub = _stub_create_work_item("epic", {"summary": "Hello", "project_key": ""}, "cap")
    assert res_stub["issue_key"] == f"PM-{expected_seq}"
    res_stub_proj = _stub_create_work_item(
        "epic", {"summary": "Hello", "project_key": "ENG"}, "cap"
    )
    assert res_stub_proj["issue_key"] == f"ENG-{expected_seq}"

    # confirm_post_stub: non-interned "ready", status > "ready" ("suggested"), posted=True in jira_preview (L242, L259)
    d_ready = d3.model_copy(update={"status": "".join(["rea", "dy"])})
    posted, _ = confirm_post_stub(d_ready)
    assert posted.jira_preview["posted"] is True
    with pytest.raises(ValueError, match="clarifying"):
        confirm_post_stub(d3.model_copy(update={"status": "suggested"}))

    # _guess_project_key: tool with "proj" and len boundaries 1, 2, 6, 7 + lowercase + program_name + whitespace-only + empty (L267-274)
    assert (
        _guess_project_key(ProgramContext(user_id="u1", tools=["jira-proj-A-ab-ABCDEFG-XY"]))
        == "XY"
    )
    assert _guess_project_key(ProgramContext(user_id="u1", tools=["jira-proj-ABCDEF"])) == "ABCDEF"
    assert _guess_project_key(ProgramContext(user_id="u1", tools=["other-ABCD"])) == "PM"
    assert (
        _guess_project_key(ProgramContext(user_id="u1", program_name="Alpha Beta Gamma Delta"))
        == "ABG"
    )
    assert _guess_project_key(ProgramContext(user_id="u1", program_name="   ")) == "PM"
    assert _guess_project_key(ProgramContext(user_id="u1", program_name="")) == "PM"

    # _build_jira_preview all defaults and populated fields (L280-289)
    p_empty = _build_jira_preview("epic", WorkItemFields())
    assert p_empty["issue_type"] == "Epic"
    assert p_empty["parent_key"] is None
    assert p_empty["assignee"] is None
    assert p_empty["due_date"] is None
    assert p_empty["will_post"] is True

    p_full = _build_jira_preview(
        "epic",
        WorkItemFields(
            issue_type="CustomType",
            parent_key="P-1",
            assignee="alice",
            due_date="2026-12-31",
        ),
    )
    assert p_full["issue_type"] == "CustomType"
    assert p_full["parent_key"] == "P-1"
    assert p_full["assignee"] == "alice"
    assert p_full["due_date"] == "2026-12-31"

    # L188: unknown clarifying question ids (< and > "goal_alignment") must NOT overwrite empty description.
    d_unknown = d2.model_copy(
        update={
            "fields": WorkItemFields(summary="Keep"),
            "clarifying_questions": [
                ClarifyingQuestion(id="aaa_note", question="?", required=False),
                ClarifyingQuestion(id="zzz_note", question="?", required=False),
            ],
        }
    )
    d_after_unknown = apply_clarifying_answers(
        d_unknown, {"aaa_note": "do not copy", "zzz_note": "do not copy either"}
    )
    assert d_after_unknown.fields.description == ""

    # L274: [:4] cap after .upper() (German 'ß'.upper() == 'SS' yields 5 chars from 3 words -> capped to 4).
    assert _guess_project_key(ProgramContext(user_id="u1", program_name="ß ß a")) == "SSSS"
