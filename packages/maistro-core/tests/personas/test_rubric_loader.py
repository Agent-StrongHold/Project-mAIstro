"""Generic RubricEval loader tests (SPEC-192 P0)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace

import pytest

import maistro.personas.rubric as rubric_module
from maistro.personas.rubric import (
    DEFAULT_TEMPLATES_DIR,
    LEGACY_DEPARTMENT_YAML,
    PERSONA_TEMPLATE_YAML,
    EvalResult,
    RubricEval,
    _source_format,
    load_evals,
    load_template,
    load_templates,
)
from maistro.personas.schema import CriterionSpec, EvalSpec, PersonaTemplateSource

FIXTURES = Path(__file__).parent / "fixtures"
LEGACY_DEPT_YAML = (
    Path(__file__).parents[3]
    / "hive-conductor"
    / "eval"
    / "departments"
    / "yaml"
    / "marketing.yaml"
)


async def test_load_persona_template_evals() -> None:
    evals = load_evals(FIXTURES / "plant_wellness_local_seller.yaml")
    assert [e.eval_name for e in evals] == ["voice_and_safety", "local_commerce"]
    assert all(e.department == "plant_wellness_local_seller" for e in evals)

    good = (
        "Watering my monstera is my grounding routine — a small win. "
        "Pet-safe pothos ready for porch pickup this weekend, DM to order. $15. "
        "What plant helps you breathe?"
    )
    result = await evals[0].score(good)
    assert result.score == 100

    bad = "This plant cures anxiety, guaranteed to fix everything pharmacologically."
    result = await evals[0].score(bad)
    assert result.score < 50
    by_name = {c["name"]: c["passed"] for c in result.details["criteria"]}
    assert by_name["no_medical_claims"] is False


async def test_new_domain_via_single_yaml_file_no_python() -> None:
    """SPEC-192 acceptance: a new domain is one YAML file, no Python changes."""
    evals = load_evals(FIXTURES / "gardening_department.yaml")
    assert evals[0].department == "gardening"
    result = await evals[0].score("Water deeply, then mulch.")
    assert result.score == 100


def test_load_templates_directory_kind_discrimination() -> None:
    templates = load_templates(FIXTURES)
    assert templates["gardening"].kind == "department"
    assert templates["plant_wellness_local_seller"].kind == "creator"


def test_native_template_records_loader_attested_source() -> None:
    path = FIXTURES / "plant_wellness_local_seller.yaml"

    template = load_template(path)

    assert template.source_provenance is not None
    assert template.source_provenance.source_format == PERSONA_TEMPLATE_YAML
    assert template.source_provenance.source_locator == str(path)


def test_loader_refuses_incomplete_source_attestation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "template.yaml"
    path.write_text("kind: creator\nid: incomplete\n", encoding="utf-8")
    monkeypatch.setattr(
        rubric_module,
        "PersonaTemplateSource",
        lambda **_: SimpleNamespace(source_format="", source_locator=""),
    )

    with pytest.raises(RuntimeError, match="source attestation is incomplete"):
        rubric_module.load_template(path)


def test_loader_refuses_when_model_drops_attested_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "template.yaml"
    path.write_text("kind: creator\nid: dropped\n", encoding="utf-8")

    class DroppingPersonaTemplate:
        def __init__(self, **_: object) -> None:
            pass

        def model_copy(self, *, update: dict[str, object]) -> SimpleNamespace:
            assert "source_provenance" in update
            return SimpleNamespace(source_provenance=None)

    monkeypatch.setattr(rubric_module, "PersonaTemplate", DroppingPersonaTemplate)

    with pytest.raises(RuntimeError, match="source attestation was not retained"):
        rubric_module.load_template(path)


@pytest.mark.skipif(not LEGACY_DEPT_YAML.exists(), reason="hive-conductor not checked out")
def test_legacy_shape_survives_normalization_as_source_provenance() -> None:
    template = load_template(LEGACY_DEPT_YAML)

    assert template.kind == "department"
    assert template.id == "marketing"
    assert template.source_provenance is not None
    assert template.source_provenance.source_format == LEGACY_DEPARTMENT_YAML
    assert template.source_provenance.source_locator == str(LEGACY_DEPT_YAML)


def test_source_cannot_self_assert_provenance(tmp_path: Path) -> None:
    path = tmp_path / "claimed.yaml"
    path.write_text(
        "kind: creator\nid: claimed\nsource_provenance: totally-not-a-valid-object\n",
        encoding="utf-8",
    )

    template = load_template(path)

    assert template.source_provenance is not None
    assert template.source_provenance.source_format == PERSONA_TEMPLATE_YAML
    assert template.source_provenance.source_locator == str(path)


def test_source_provenance_is_not_copied_into_exported_template_content() -> None:
    template = load_template(FIXTURES / "plant_wellness_local_seller.yaml")

    assert "source_provenance" not in template.model_dump(mode="json")


def test_load_templates_missing_dir_is_empty() -> None:
    assert load_templates(FIXTURES / "does-not-exist") == {}


@pytest.mark.skipif(not LEGACY_DEPT_YAML.exists(), reason="hive-conductor not checked out")
async def test_legacy_department_yaml_shape_loads() -> None:
    """Behavior-preserving: the migrated hive-conductor department YAML loads as-is."""
    template = load_template(LEGACY_DEPT_YAML)
    assert template.kind == "department"
    assert template.id == "marketing"
    evals = load_evals(LEGACY_DEPT_YAML)
    assert {e.eval_name for e in evals} >= {"brand_voice", "cta_clarity"}
    result = await evals[0].score("Our trusted, innovative platform. Sign up today!")
    assert 0 <= result.score <= 100


def test_invalid_binding_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "kind: creator\nid: bad\nevals: []\nspawns:\n  - agent: a\n    scored_by: [nope]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown evals"):
        load_template(bad)


def test_default_templates_dir_points_to_templates_subdirectory() -> None:
    assert Path(rubric_module.__file__).parent / "templates" == DEFAULT_TEMPLATES_DIR
    assert DEFAULT_TEMPLATES_DIR.name == "templates"


async def test_eval_result_is_frozen_and_reports_exact_points_max_and_zero_weight() -> None:
    empty_eval = RubricEval("dept", EvalSpec(name="empty", criteria=[]))
    empty_result = await empty_eval.score("anything")
    assert empty_result.score == 0
    assert isinstance(empty_result, EvalResult)
    with pytest.raises(FrozenInstanceError):
        empty_result.score = 99  # type: ignore[misc]

    mixed_eval = RubricEval(
        "dept",
        EvalSpec(
            name="mixed",
            criteria=[
                CriterionSpec(
                    name="c_pass", weight=3, check={"op": "keywords_any", "words": ["hello"]}
                ),
                CriterionSpec(
                    name="c_fail", weight=7, check={"op": "keywords_any", "words": ["missing"]}
                ),
            ],
        ),
    )
    mixed_result = await mixed_eval.score("hello world")
    assert mixed_result.score == 30
    assert mixed_result.details["criteria"] == [
        {"name": "c_pass", "passed": True, "points": 3, "max": 3},
        {"name": "c_fail", "passed": False, "points": 0, "max": 7},
    ]


async def test_score_forwards_context_dict_to_vocabulary_evaluator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, object]] = []

    def fake_evaluate(check: dict[str, object], output: str, ctx: dict[str, object]) -> bool:
        seen.append(ctx)
        return ctx.get("allow") is True

    monkeypatch.setattr(rubric_module, "evaluate", fake_evaluate)
    rubric = RubricEval(
        "dept",
        EvalSpec(name="ctx_check", criteria=[CriterionSpec(name="c", weight=1, check={})]),
    )
    res = await rubric.score("out", context={"allow": True})
    assert res.score == 100
    assert seen == [{"allow": True}]


def test_source_format_distinguishes_legacy_and_native_shapes() -> None:
    assert _source_format({"department": "marketing"}) == LEGACY_DEPARTMENT_YAML
    assert _source_format({"id": "marketing", "department": "marketing"}) == PERSONA_TEMPLATE_YAML
    assert _source_format({"kind": "creator"}) == PERSONA_TEMPLATE_YAML


@pytest.mark.parametrize(
    ("source_format", "source_locator"),
    [
        ("", "/tmp/template.yaml"),
        ("persona_template_yaml", ""),
    ],
)
def test_loader_refuses_partially_empty_source_attestation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_format: str,
    source_locator: str,
) -> None:
    path = tmp_path / "template.yaml"
    path.write_text("kind: creator\nid: partial\n", encoding="utf-8")
    monkeypatch.setattr(
        rubric_module,
        "PersonaTemplateSource",
        lambda **_: SimpleNamespace(source_format=source_format, source_locator=source_locator),
    )
    with pytest.raises(RuntimeError, match="source attestation is incomplete"):
        rubric_module.load_template(path)


def test_loader_accepts_equal_distinct_provenance_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "template.yaml"
    path.write_text("kind: creator\nid: equal_copy\n", encoding="utf-8")

    class CopyingPersonaTemplate:
        def __init__(self, **_: object) -> None:
            self.source_provenance: PersonaTemplateSource | None = None

        def model_copy(self, *, update: dict[str, object]) -> CopyingPersonaTemplate:
            prov = update["source_provenance"]
            assert isinstance(prov, PersonaTemplateSource)
            clone = CopyingPersonaTemplate()
            clone.source_provenance = PersonaTemplateSource(
                source_format=prov.source_format,
                source_locator=prov.source_locator,
            )
            assert clone.source_provenance is not prov
            return clone

    monkeypatch.setattr(rubric_module, "PersonaTemplate", CopyingPersonaTemplate)
    loaded = rubric_module.load_template(path)
    assert loaded.source_provenance is not None
    assert loaded.source_provenance.source_locator == str(path)
