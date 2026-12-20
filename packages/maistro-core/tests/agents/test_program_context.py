"""program_context.py — per-persona interview registry (Persona/Workspace Phase B)."""

from __future__ import annotations

from maistro.agents.program_context import (
    INTERVIEW_STEPS,
    INTERVIEW_TEMPLATES,
    ProgramContext,
    apply_guidance,
    apply_interview_answer,
    context_for_task,
    current_interview_question,
    interview_steps_for,
)


def test_interview_steps_alias_matches_pm_fleet_template() -> None:
    """Backward-compat: existing INTERVIEW_STEPS consumers (maistro.agents.hyperagent)
    must see exactly today's fixed 5-question PM Fleet script, unchanged."""
    assert INTERVIEW_TEMPLATES["pm_fleet"] == INTERVIEW_STEPS
    assert len(INTERVIEW_STEPS) == 5


def test_unknown_use_case_falls_back_to_generic() -> None:
    assert interview_steps_for("some_new_persona") == INTERVIEW_TEMPLATES["_generic"]


def test_default_use_case_is_pm_fleet() -> None:
    ctx = ProgramContext.empty("u1")
    q = current_interview_question(ctx)
    assert q == INTERVIEW_TEMPLATES["pm_fleet"][0]


def test_generic_use_case_asks_generic_questions() -> None:
    ctx = ProgramContext.empty("u1", project_id="ws-canvas")
    q = current_interview_question(ctx, use_case="canvas_creative")
    assert q == INTERVIEW_TEMPLATES["_generic"][0]


def test_generic_interview_completes_after_its_own_shorter_script() -> None:
    ctx = ProgramContext.empty("u1", project_id="ws-canvas")
    for answer in ["My Workspace", "Ship the thing", "GitHub", "Never delete prod"]:
        ctx = apply_interview_answer(ctx, answer, use_case="canvas_creative")
    assert ctx.interview_complete is True
    assert ctx.interview_step == len(INTERVIEW_TEMPLATES["_generic"])


def test_pm_fleet_five_question_flow_is_unchanged() -> None:
    ctx = ProgramContext.empty("u1")
    answers = [
        "Q3 Platform Migration",
        "Ship auth v2\nCut latency 30%",
        "Jira, GitHub, Slack",
        "Vendor API rate limits",
        "VP Eng, Design Lead",
    ]
    for answer in answers:
        ctx = apply_interview_answer(ctx, answer)
    assert ctx.interview_complete is True
    assert ctx.program_name == "Q3 Platform Migration"
    assert ctx.goals == ["Ship auth v2", "Cut latency 30%"]
    assert ctx.stakeholders == ["VP Eng", "Design Lead"]


def test_generic_interview_finalization_uses_neutral_wording_not_pm_phrasing() -> None:
    """A non-PM persona finishing the generic interview must not get PM-specific
    'dependency'/'milestone' phrasing injected into its context."""
    ctx = ProgramContext.empty("u1", project_id="ws-canvas")
    for answer in ["My Workspace", "Ship the thing", "GitHub", "Never delete prod"]:
        ctx = apply_interview_answer(ctx, answer, use_case="canvas_creative")
    assert ctx.interview_complete is True
    assert ctx.summary.startswith("Workspace: My Workspace.")
    assert "Program:" not in ctx.summary
    for q in ctx.open_questions:
        assert "dependency" not in q.lower()
        assert "milestone" not in q.lower()


def test_pm_fleet_finalization_keeps_its_original_wording() -> None:
    ctx = ProgramContext.empty("u1")
    answers = [
        "Q3 Platform Migration",
        "Ship auth v2",
        "Jira, GitHub, Slack",
        "Vendor API rate limits",
        "VP Eng, Design Lead",
    ]
    for answer in answers:
        ctx = apply_interview_answer(ctx, answer)
    assert ctx.summary.startswith("Program: Q3 Platform Migration.")
    assert ctx.open_questions == [
        "What is the single highest-risk dependency this month?",
        "Which milestone should we protect first?",
    ]


def test_two_workspaces_for_one_user_track_independent_interview_progress() -> None:
    """Phase B acceptance bar: two personas for the same user run independently."""
    pm_ctx = ProgramContext.empty("u1", project_id="ws-pm")
    canvas_ctx = ProgramContext.empty("u1", project_id="ws-canvas")

    pm_ctx = apply_interview_answer(pm_ctx, "Q3 Platform Migration")
    assert pm_ctx.interview_step == 1
    assert canvas_ctx.interview_step == 0  # untouched

    canvas_ctx = apply_interview_answer(canvas_ctx, "My Workspace", use_case="canvas_creative")
    assert canvas_ctx.interview_step == 1
    assert pm_ctx.interview_step == 1  # still independent

    assert pm_ctx.project_id == "ws-pm"
    assert canvas_ctx.project_id == "ws-canvas"
    assert pm_ctx.user_id == canvas_ctx.user_id == "u1"


class TestCustomInterviewSteps:
    """A persona's own declared interview script (PersonaTemplate.interview,
    threaded through as `custom_steps`) takes priority over both the canned
    use_case scripts and the generic fallback -- PersonaWizard's authoring
    slice."""

    _CUSTOM = (
        {"field": "program_name", "agent": "host", "question": "What's this workspace for?"},
        {"field": "vibe", "agent": "host", "question": "What vibe are we going for?"},
    )

    def test_custom_steps_win_over_the_generic_fallback(self) -> None:
        assert interview_steps_for("brand_new_persona", self._CUSTOM) == self._CUSTOM

    def test_custom_steps_win_over_a_known_use_cases_canned_script(self) -> None:
        assert interview_steps_for("pm_fleet", self._CUSTOM) == self._CUSTOM

    def test_empty_custom_steps_falls_back_to_use_case_resolution(self) -> None:
        assert interview_steps_for("pm_fleet", ()) == INTERVIEW_TEMPLATES["pm_fleet"]
        assert interview_steps_for("pm_fleet", None) == INTERVIEW_TEMPLATES["pm_fleet"]

    def test_current_interview_question_uses_custom_steps(self) -> None:
        ctx = ProgramContext.empty("u1", project_id="ws-1")
        q = current_interview_question(ctx, use_case="brand_new_persona", custom_steps=self._CUSTOM)
        assert q == self._CUSTOM[0]

    def test_apply_interview_answer_advances_through_custom_steps(self) -> None:
        ctx = ProgramContext.empty("u1", project_id="ws-1")
        ctx = apply_interview_answer(
            ctx, "A dinner party planner", use_case="brand_new_persona", custom_steps=self._CUSTOM
        )
        assert ctx.interview_step == 1
        assert ctx.program_name == "A dinner party planner"  # known field -> typed capture

        ctx = apply_interview_answer(
            ctx, "Warm and playful", use_case="brand_new_persona", custom_steps=self._CUSTOM
        )
        assert ctx.interview_step == 2
        assert ctx.interview_complete is True
        # "vibe" isn't a known ProgramContext field -- still captured as a
        # freeform fact rather than silently dropped.
        assert any("vibe" in f and "Warm and playful" in f for f in ctx.facts)


def test_program_context_mutation_contracts() -> None:
    # L56 @staticmethod works via both class and instance
    assert isinstance(ProgramContext.__dict__["empty"], staticmethod)
    base = ProgramContext.empty("u1")
    from_inst = base.empty("u2")
    assert from_inst.user_id == "u2"

    # L163/L181/L182 step >= len(steps) at exact == and > (both incomplete)
    one_step = ({"field": "program_name", "agent": "host", "question": "Name?"},)
    at_eq = base.model_copy(update={"interview_step": 1, "interview_complete": False})
    at_gt = base.model_copy(update={"interview_step": 2, "interview_complete": False})
    assert current_interview_question(at_eq, custom_steps=one_step) is None
    assert current_interview_question(at_gt, custom_steps=one_step) is None
    done_eq = apply_interview_answer(at_eq, "ans", custom_steps=one_step)
    done_gt = apply_interview_answer(at_gt, "ans", custom_steps=one_step)
    assert done_eq.interview_complete is True
    assert done_gt.interview_complete is True

    # L176 if not answer or ctx.interview_complete
    assert apply_interview_answer(base, "   ", custom_steps=one_step) == base
    already_done = base.model_copy(update={"interview_complete": True})
    assert apply_interview_answer(already_done, "valid", custom_steps=one_step) == already_done

    # L200-L212 all 5 fields with fresh non-interned names + boundary unknown fields ("aaa", "rrr", "zzz")
    # plus L220-L221 goals[:3] and tools[:4] truncation on final step
    steps = (
        {"field": "".join(["program", "_name"]), "agent": "h", "question": "q1"},
        {"field": "".join(["go", "als"]), "agent": "h", "question": "q2"},
        {"field": "".join(["to", "ols"]), "agent": "h", "question": "q3"},
        {"field": "".join(["con", "straints"]), "agent": "h", "question": "q4"},
        {"field": "aaa", "agent": "h", "question": "q0"},
        {"field": "".join(["stake", "holders"]), "agent": "h", "question": "q6"},
        {"field": "rrr", "agent": "h", "question": "q5"},
        {"field": "zzz", "agent": "h", "question": "q7"},
    )
    c = ProgramContext.empty("u1")
    answers = [
        "Apollo",
        "g1, g2, g3, g4",
        "t1, t2, t3, t4, t5",
        "c1, c2",
        "ignored-a",
        "s1, s2",
        "ignored-r",
        "ignored-z",
    ]
    for ans in answers:
        c = apply_interview_answer(c, ans, custom_steps=steps)
    assert c.interview_complete is True
    assert c.program_name == "Apollo"
    assert c.goals == ["g1", "g2", "g3", "g4"]
    assert c.tools == ["t1", "t2", "t3", "t4", "t5"]
    assert c.constraints == ["c1", "c2"]
    assert c.stakeholders == ["s1", "s2"]
    assert "Goals: g1, g2, g3." in c.summary
    assert "g4" not in c.summary
    assert "Tools: t1, t2, t3, t4." in c.summary
    assert "t5" not in c.summary

    # L216 >= len(steps) vs is len(steps) (non-cached int > 256)
    big_steps = tuple({"field": "x", "agent": "h", "question": "q"} for _ in range(260))
    c_big = base.model_copy(update={"interview_step": 259, "interview_complete": False})
    c_big_done = apply_interview_answer(c_big, "final", custom_steps=big_steps)
    assert c_big_done.interview_complete is True

    # L239/L245/L247/L252/L253 apply_guidance
    assert apply_guidance(base, "   ") == base
    c_plain = apply_guidance(base, "ship feature fast")
    assert c_plain.open_questions == []
    assert c_plain.guidance_log == ["ship feature fast"]
    c_q = apply_guidance(base, "when does it ship?")
    assert c_q.open_questions == ["when does it ship?"]
    c_risk = apply_guidance(base, "major blocker in api")
    assert c_risk.open_questions == ["Validate RAID entries against latest guidance"]

    seeded = base.model_copy(
        update={
            "facts": [f"f{i}" for i in range(55)],
            "open_questions": [f"q{i}" for i in range(25)],
            "guidance_log": [f"g{i}" for i in range(7)],
        }
    )
    capped = apply_guidance(seeded, "is there a dependency?")
    assert len(capped.facts) == 50
    assert capped.facts[0] == "f6"
    assert capped.facts[-1] == "Guidance: is there a dependency?"
    assert len(capped.open_questions) == 20
    assert capped.open_questions[0] == "q7"
    assert capped.open_questions[-2:] == [
        "is there a dependency?",
        "Validate RAID entries against latest guidance",
    ]

    # L268/L269 context_for_task slicing [-3:] and [:5]
    payload = context_for_task(seeded)
    assert payload["recent_guidance"] == ["g4", "g5", "g6"]
    assert payload["open_questions"] == ["q0", "q1", "q2", "q3", "q4"]
