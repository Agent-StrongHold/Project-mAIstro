"""PersonaTemplate schema tests — kind: workspace + brand/ui_scope (persona/workspace system)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from maistro.personas.rubric import load_template
from maistro.personas.schema import (
    BrandSpec,
    CriterionSpec,
    EvalSpec,
    InterviewQuestionSpec,
    PersonaTemplate,
    PersonaTemplateSource,
    SpawnSpec,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_workspace_kind_is_a_valid_discriminator() -> None:
    template = PersonaTemplate(kind="workspace", id="x")
    assert template.kind == "workspace"


def test_brand_and_ui_scope_default_empty() -> None:
    template = PersonaTemplate(kind="department", id="x")
    assert template.brand == BrandSpec()
    assert template.ui_scope == []


def test_interview_defaults_empty() -> None:
    template = PersonaTemplate(kind="workspace", id="x")
    assert template.interview == []


def test_interview_accepts_a_custom_question_script() -> None:
    template = PersonaTemplate(
        kind="workspace",
        id="dinner_party",
        interview=[
            {"field": "program_name", "agent": "host", "question": "What's the occasion?"},
            {"field": "vibe", "question": "What vibe are we going for?"},
        ],
    )
    assert template.interview == [
        InterviewQuestionSpec(field="program_name", agent="host", question="What's the occasion?"),
        InterviewQuestionSpec(field="vibe", agent="intake", question="What vibe are we going for?"),
    ]


def test_loads_workspace_template_with_brand_and_ui_scope() -> None:
    template = load_template(FIXTURES / "pm_fleet_minimal.yaml")
    assert template.kind == "workspace"
    assert template.brand.display_name == "PM Fleet"
    assert template.brand.icon == "🐝"
    assert template.ui_scope == [
        "program",
        "missions",
        "integrations",
        "work_items",
        "credentials",
    ]
    assert [s.agent for s in template.spawns] == ["intake", "program_manager"]


def test_persona_schema_mutation_contracts() -> None:
    # L38 EvalSpec.tier == 1 & L60 SpawnSpec.inherits_voice is True
    assert EvalSpec(name="e1").tier == 1
    assert SpawnSpec(agent="a1").inherits_voice is True

    # L101 PersonaTemplateSource frozen=True & L126 source_provenance exclude=True, repr=False
    src = PersonaTemplateSource(source_format="yaml", source_locator="secret/path.yaml")
    with pytest.raises(ValidationError):
        src.source_format = "json"  # type: ignore[misc]
    tpl_prov = PersonaTemplate(id="p-prov", source_provenance=src)
    assert "source_provenance" not in tpl_prov.model_dump()
    assert "source_provenance" not in repr(tpl_prov)
    assert "secret/path.yaml" not in repr(tpl_prov)

    # L128/L132 legacy department shape normalisation & (and vs or) when both id and department present
    legacy = PersonaTemplate.model_validate({"department": "engineering"})
    assert legacy.id == "engineering"
    assert legacy.kind == "department"
    both_keys = PersonaTemplate.model_validate({"id": "keep-me", "department": "ignore-me"})
    assert both_keys.id == "keep-me"

    # L138/L142/L143/L148 _validate_bindings: proper subset of evals & criteria must pass (kills &, |, ^),
    # while unknown evals or unknown hard_gates must raise (kills removing validator & zero-iter loop)
    valid = PersonaTemplate(
        id="p-valid",
        evals=[
            EvalSpec(
                name="e1",
                criteria=[
                    CriterionSpec(name="c1", weight=1, check={}),
                    CriterionSpec(name="c2", weight=1, check={}),
                ],
            ),
            EvalSpec(name="e2"),
        ],
        spawns=[SpawnSpec(agent="w", scored_by=["e1"], hard_gates=["c1"])],
    )
    assert len(valid.spawns) == 1

    with pytest.raises(ValidationError, match="scored_by"):
        PersonaTemplate(
            id="p-bad-eval",
            evals=[EvalSpec(name="e1")],
            spawns=[SpawnSpec(agent="w", scored_by=["missing_eval"])],
        )
    with pytest.raises(ValidationError, match="hard_gates"):
        PersonaTemplate(
            id="p-bad-gate",
            evals=[EvalSpec(name="e1", criteria=[CriterionSpec(name="c1", weight=1, check={})])],
            spawns=[SpawnSpec(agent="w", hard_gates=["missing_crit"])],
        )
