"""Tests for maistro-catalog package."""

from __future__ import annotations

import pytest

from maistro_catalog import (
    ProductFormat,
    ProductTemplate,
    create_widget_manifests,
    load_format_from_yaml,
    load_template_from_yaml,
)


class TestProductTemplate:
    """Tests for ProductTemplate model."""

    def test_load_dragons_new_friend_template(self):
        """Test loading the BookMaker dragons-new-friend template."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        assert isinstance(template, ProductTemplate)
        assert template.slug == "dragons-new-friend"
        assert template.display_title == "The Dragon's New Friend"
        assert template.title_pattern == "{child_name} and the Dragon's New Friend"
        assert template.age_range == [3, 8]
        assert template.page_count == 32
        assert template.illustration_style == "full_color"
        assert "picture_book" in template.compatible_products
        assert "picture_book_landscape" in template.compatible_products

    def test_template_required_variables(self):
        """Test required variables are parsed correctly."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        required = template.required_variables
        assert len(required) == 3

        child_name = next(v for v in required if v.id == "child_name")
        assert child_name.label == "Child's first name"
        assert child_name.type == "text"
        assert child_name.required is True
        assert child_name.validation is not None
        assert child_name.validation.max_length == 20
        assert child_name.validation.pattern == "^[A-Za-z]+$"

        child_age = next(v for v in required if v.id == "child_age")
        assert child_age.type == "number"
        assert child_age.validation.min_value == 2
        assert child_age.validation.max_value == 12

        child_photo = next(v for v in required if v.id == "child_photo")
        assert child_photo.type == "photo"

    def test_template_optional_variables(self):
        """Test optional variables are parsed correctly."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        optional = template.optional_variables
        assert len(optional) == 3

        pet_name = next(v for v in optional if v.id == "pet_name")
        assert pet_name.required is False
        assert pet_name.placeholder == "e.g. Fluffy"

    def test_template_wizard_steps(self):
        """Test wizard steps are parsed correctly."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        steps = template.wizard_steps
        assert len(steps) == 4

        step1 = steps[0]
        assert step1.id == "child_info"
        assert step1.title == "About the star"
        assert "child_name" in step1.fields
        assert "child_age" in step1.fields

        step2 = steps[1]
        assert step2.id == "photo_upload"
        assert "child_photo" in step2.fields

    def test_template_validate_input_valid(self):
        """Test validating valid input."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma",
                "child_age": 5,
                "child_photo": "base64_photo_data",
                "pet_name": "Fluffy",
                "favorite_color": "blue",
            }
        )

        assert result.is_valid is True
        assert len(result.errors) == 0
        assert result.validated_data["child_name"] == "Emma"
        assert result.validated_data["child_age"] == 5

    def test_template_validate_input_missing_required(self):
        """Test validating input with missing required fields."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma",
                # missing child_age and child_photo
            }
        )

        assert result.is_valid is False
        assert "child_age" in result.errors
        assert "child_photo" in result.errors
        assert any("required" in e for e in result.errors["child_age"])

    def test_template_validate_input_invalid_pattern(self):
        """Test validating input with invalid pattern."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma123",  # Invalid: contains numbers
                "child_age": 5,
                "child_photo": "base64_photo_data",
            }
        )

        assert result.is_valid is False
        assert "child_name" in result.errors
        assert any("pattern" in e.lower() for e in result.errors["child_name"])

    def test_template_validate_input_out_of_range(self):
        """Test validating input with out-of-range number."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma",
                "child_age": 15,  # Invalid: max is 12
                "child_photo": "base64_photo_data",
            }
        )

        assert result.is_valid is False
        assert "child_age" in result.errors

    def test_template_get_variable_spec(self):
        """Test getting variable spec by ID."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        var = template.get_variable_spec("child_name")
        assert var is not None
        assert var.id == "child_name"

        var = template.get_variable_spec("pet_name")
        assert var is not None
        assert var.id == "pet_name"

        var = template.get_variable_spec("nonexistent")
        assert var is None

    def test_template_render_wizard_step(self):
        """Test rendering a wizard step."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        render = template.render_wizard_step("child_info", {"child_name": "Emma"})

        assert render.step.id == "child_info"
        assert len(render.fields) == 2
        assert render.fields[0].spec.id == "child_name"
        assert render.fields[0].value == "Emma"
        assert render.fields[1].spec.id == "child_age"
        assert render.fields[1].value is None
        assert render.is_complete is False  # child_age is required but not provided
        assert render.can_advance is False

    def test_template_render_wizard_step_complete(self):
        """Test rendering a wizard step with all required fields."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        render = template.render_wizard_step("child_info", {"child_name": "Emma", "child_age": 5})

        assert render.is_complete is True
        assert render.can_advance is True

    def test_template_render_wizard_step_field_validation_error(self):
        """A rendered field that fails validation carries the error and blocks the step."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        render = template.render_wizard_step(
            "child_info", {"child_name": "Emma123", "child_age": 5}
        )

        name_field = render.fields[0]
        assert name_field.value == "Emma123"
        assert name_field.error is not None
        assert "pattern" in name_field.error.lower()
        assert name_field.warning is None
        # The value is non-empty, but the validation error still blocks the step.
        assert render.is_complete is False
        assert render.can_advance is False

    def test_template_render_wizard_step_missing_required_error(self):
        """A missing required field renders with an explicit error naming the label."""
        template = load_template_from_yaml("templates/dragons_new_friend.yaml")

        render = template.render_wizard_step("child_info", {"child_age": 5})

        name_field = render.fields[0]
        assert name_field.value is None
        assert name_field.error == "Child's first name is required"
        age_field = render.fields[1]
        assert age_field.value == 5
        assert age_field.error is None
        assert render.is_complete is False
        assert render.can_advance is False

    def test_template_render_wizard_step_optional_field_error_blocks_advance(self):
        """An optional field's validation error also blocks the step; clearing it unblocks."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        render = template.render_wizard_step("preferences", {"favorite_animal": "Unicorn"})

        animal = render.fields[0]
        assert animal.spec.id == "favorite_animal"
        assert animal.spec.required is False
        assert animal.error is not None
        assert "Must be one of:" in animal.error
        # The preferences step has no required fields, so the error is the only blocker.
        assert render.is_complete is False
        assert render.can_advance is False

        ok_render = template.render_wizard_step("preferences", {})
        assert all(f.error is None for f in ok_render.fields)
        assert ok_render.is_complete is True
        assert ok_render.can_advance is True

    def test_template_versioning_and_parent_lineage(self):
        """Test version increments and parent lineage coerce per the protocol contract."""
        from uuid import UUID

        from pydantic import ValidationError

        # The concrete model (types.ProductTemplate) — the package's top-level
        # ProductTemplate name is the runtime_checkable protocol used for
        # isinstance conformance checks above.
        from maistro_catalog.types import (
            ProductTemplate as ConcreteProductTemplate,
        )

        parent = load_template_from_yaml("templates/dragons_new_friend.yaml")

        # A revised template declares version 2 and names its parent by id.
        child = ConcreteProductTemplate(
            slug="dragons-new-friend-v2",
            display_title=parent.display_title,
            title_pattern=parent.title_pattern,
            version=2,
            parent_template_id="01933e2a-0000-7000-8000-000000000001",
        )
        assert child.version == 2
        assert isinstance(child.parent_template_id, UUID)
        assert child.parent_template_id == UUID("01933e2a-0000-7000-8000-000000000001")

        # A fresh template defaults to version 1 with no lineage, and the
        # loaded YAML without explicit version fields holds that default.
        assert parent.version == 1
        assert parent.parent_template_id is None

        # Degenerate paths: version must be >= 1, parent id must be a real UUID.
        with pytest.raises(ValidationError):
            ConcreteProductTemplate(
                slug="bad-version",
                display_title="x",
                title_pattern="x",
                version=0,
            )
        with pytest.raises(ValidationError):
            ConcreteProductTemplate(
                slug="bad-parent",
                display_title="x",
                title_pattern="x",
                parent_template_id="not-a-uuid",
            )

    def test_wizard_step_unknown_field_rejected(self):
        """A wizard step naming a variable that does not exist fails at construction.

        render_wizard_step drops step field IDs that match no variable; without
        this validator a typo'd YAML field id would silently vanish from the
        render and a step naming only ghost fields would report is_complete.
        """
        from pydantic import ValidationError

        from maistro_catalog.types import (
            ProductTemplate as ConcreteProductTemplate,
        )
        from maistro_catalog.types import (
            VariableSpec,
            WizardStep,
        )

        with pytest.raises(ValidationError) as excinfo:
            ConcreteProductTemplate(
                slug="ghost-field",
                display_title="t",
                title_pattern="t",
                required_variables=[
                    VariableSpec(id="real", label="Real", type="text"),
                ],
                wizard_steps=[
                    WizardStep(
                        id="typo_step",
                        title="s",
                        description="s",
                        fields=["TYPO_not_a_variable"],
                    )
                ],
            )
        message = str(excinfo.value)
        assert "typo_step" in message
        assert "TYPO_not_a_variable" in message

    def test_wizard_step_unknown_field_fails_closed_via_yaml(self, tmp_path):
        """A catalog YAML with a ghost wizard field fails to load (no silent skip)."""
        yaml_text = """
slug: broken-template
display_title: Broken
title_pattern: "{child_name} broken"
required_variables:
  - id: child_name
    label: Child's first name
    type: text
wizard_steps:
  - id: child_info
    title: About the star
    description: s
    fields:
      - child_name
      - favourit_colour_typo
"""
        path = tmp_path / "broken.yaml"
        path.write_text(yaml_text, encoding="utf-8")

        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="favourit_colour_typo"):
            load_template_from_yaml(path)


class TestProductFormat:
    """Tests for ProductFormat model."""

    def test_load_picture_book_format(self):
        """Test loading picture book format."""
        format = load_format_from_yaml("formats/picture_book.yaml")

        assert isinstance(format, ProductFormat)
        assert format.id == "picture_book"
        assert format.name == "Picture Book (Small Square)"
        assert format.trim_width_in == 7.5
        assert format.trim_height_in == 7.5
        assert format.bleed_in == 0.125
        assert format.binding == "Perfect"
        assert format.paper == "80# Coated White"
        assert format.color_mode == "Full Color"
        assert format.page_count == 32
        assert format.min_pages == 32
        assert format.max_pages == 800
        assert format.base_price_usd == 2.07
        assert format.per_page_price_usd == 0.2065
        assert format.retail_price_usd == 24.99
        assert format.is_active is True

    def test_load_picture_book_landscape_format(self):
        """Test loading landscape picture book format."""
        format = load_format_from_yaml("formats/picture_book_landscape.yaml")

        assert format.id == "picture_book_landscape"
        assert format.trim_width_in == 9.0
        assert format.trim_height_in == 7.0

    def test_load_coloring_standard_format(self):
        """Test loading standard coloring book format."""
        format = load_format_from_yaml("formats/coloring_standard.yaml")

        assert format.id == "coloring_standard"
        assert format.color_mode == "Black & White"
        assert format.binding == "Perfect"
        assert format.paper == "60# Uncoated White"
        assert "bold_simple" in format.art_styles
        assert "detailed_ornate" in format.art_styles

    def test_load_coloring_premium_format(self):
        """Test loading premium coloring book format."""
        format = load_format_from_yaml("formats/coloring_premium.yaml")

        assert format.id == "coloring_premium"
        assert format.binding == "Coil"
        assert format.page_count == 150
        assert format.min_pages == 2
        assert format.max_pages == 470
        assert len(format.interest_themes) > 0
        assert format.interest_pages_per_theme == 25

    def test_format_print_cost(self):
        """Test print cost calculation."""
        format = load_format_from_yaml("formats/picture_book.yaml")

        cost = format.print_cost(quantity=1)
        # print_cost does: round(base + page_count * per_page, 2)
        unit_cost = format.base_price_usd + (format.page_count * format.per_page_price_usd)
        expected = round(unit_cost, 2)
        assert cost == expected

        cost_5 = format.print_cost(quantity=5)
        # print_cost does: round(unit * quantity, 2) where unit = base + page_count * per_page
        expected_5 = round(unit_cost * 5, 2)
        assert cost_5 == expected_5

    def test_format_margin(self):
        """Test margin calculation."""
        format = load_format_from_yaml("formats/picture_book.yaml")

        margin = format.margin()
        expected = round(24.99 - format.print_cost(), 2)
        assert margin == expected

        margin_custom = format.margin(retail=30.00)
        expected_custom = round(30.00 - format.print_cost(), 2)
        assert margin_custom == expected_custom

    def test_format_dimensions_in_points(self):
        """Test dimension conversions to points."""
        format = load_format_from_yaml("formats/picture_book.yaml")

        assert format.trim_width_pt() == 7.5 * 72
        assert format.trim_height_pt() == 7.5 * 72
        assert format.bleed_width_pt() == (7.5 + 2 * 0.125) * 72
        assert format.bleed_height_pt() == (7.5 + 2 * 0.125) * 72

    def test_format_spine_width(self):
        """Test spine width calculation."""
        format = load_format_from_yaml("formats/picture_book.yaml")

        spine = format.spine_width_in()
        expected = (32 / 444) + 0.06
        assert abs(spine - expected) < 0.001

    def test_format_cover_dimensions(self):
        """Test cover dimension calculations."""
        format = load_format_from_yaml("formats/picture_book.yaml")

        cover_w = format.cover_width_pt()
        cover_h = format.cover_height_pt()

        # Cover width = bleed + trim + spine + trim + bleed
        expected_w = (0.125 + 7.5 + format.spine_width_in() + 7.5 + 0.125) * 72
        expected_h = (0.125 + 7.5 + 0.125) * 72

        assert abs(cover_w - expected_w) < 0.01
        assert abs(cover_h - expected_h) < 0.01


class TestNonBookTemplate:
    """Tests for non-book template (coloring book) to verify package reusability."""

    def test_load_jungle_coloring_template(self):
        """Test loading the jungle coloring template (non-book pattern)."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        assert isinstance(template, ProductTemplate)
        assert template.slug == "jungle-coloring-adventure"
        assert template.display_title == "Jungle Coloring Adventure"
        assert template.illustration_style == "line_art"
        assert "coloring_standard" in template.compatible_products
        assert "coloring_premium" in template.compatible_products

    def test_coloring_template_variables(self):
        """Test coloring template has correct variable types."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        required = template.required_variables
        assert len(required) == 2

        child_name = next(v for v in required if v.id == "child_name")
        assert child_name.validation.pattern == "^[A-Za-z]+$"

        child_age = next(v for v in required if v.id == "child_age")
        assert child_age.validation.min_value == 3
        assert child_age.validation.max_value == 10

    def test_coloring_template_optional_variables(self):
        """Test coloring template optional variables include select and boolean."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        optional = template.optional_variables
        assert len(optional) == 2

        favorite_animal = next(v for v in optional if v.id == "favorite_animal")
        assert favorite_animal.type == "select"
        assert favorite_animal.validation.options is not None
        assert "Tiger" in favorite_animal.validation.options

        include_name = next(v for v in optional if v.id == "include_name_on_pages")
        assert include_name.type == "boolean"

    def test_coloring_template_validate_boolean(self):
        """Test validating boolean field."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma",
                "child_age": 5,
                "include_name_on_pages": True,
            }
        )

        assert result.is_valid is True
        assert result.validated_data["include_name_on_pages"] is True

    def test_coloring_template_validate_select(self):
        """Test validating select field."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma",
                "child_age": 5,
                "favorite_animal": "Tiger",
            }
        )

        assert result.is_valid is True
        assert result.validated_data["favorite_animal"] == "Tiger"

    def test_coloring_template_validate_invalid_select(self):
        """Test validating invalid select option."""
        template = load_template_from_yaml("templates/jungle_coloring.yaml")

        result = template.validate_input(
            {
                "child_name": "Emma",
                "child_age": 5,
                "favorite_animal": "Unicorn",  # Not in options
            }
        )

        assert result.is_valid is False
        assert "favorite_animal" in result.errors


class TestWidgetManifests:
    """Tests for widget manifests."""

    def test_create_widget_manifests(self):
        """Test creating standard widget manifests."""
        manifests = create_widget_manifests()

        assert len(manifests) == 3

        widget_ids = {m.widget_id for m in manifests}
        assert "catalog.product_form" in widget_ids
        assert "catalog.wizard_step" in widget_ids
        assert "catalog.catalog_picker" in widget_ids

    def test_product_form_manifest(self):
        """Test product form widget manifest."""
        manifests = create_widget_manifests()
        form = next(m for m in manifests if m.widget_id == "catalog.product_form")

        assert form.widget_type == "product_form"
        assert "catalog.product.configure" in form.capabilities
        assert "format_id" in form.config_schema["properties"]
        assert form.config_schema["required"] == ["format_id"]

    def test_wizard_step_manifest(self):
        """Test wizard step widget manifest."""
        manifests = create_widget_manifests()
        wizard = next(m for m in manifests if m.widget_id == "catalog.wizard_step")

        assert wizard.widget_type == "wizard_step"
        assert "catalog.template.wizard_step" in wizard.capabilities
        assert "template_id" in wizard.config_schema["properties"]
        assert "step_id" in wizard.config_schema["properties"]

    def test_catalog_picker_manifest(self):
        """Test catalog picker widget manifest."""
        manifests = create_widget_manifests()
        picker = next(m for m in manifests if m.widget_id == "catalog.catalog_picker")

        assert picker.widget_type == "catalog_picker"
        assert "catalog.browse" in picker.capabilities
        assert "catalog.select" in picker.capabilities
        assert picker.config_schema["properties"]["mode"]["enum"] == ["template", "format", "both"]


class TestLoadAll:
    """Tests for loading all templates/formats from directories."""

    def test_load_all_templates(self):
        """Test loading all templates from directory."""
        from maistro_catalog import load_all_templates_from_dir  # public re-export

        templates = load_all_templates_from_dir("templates")

        assert len(templates) >= 2  # dragons-new-friend + jungle-coloring
        slugs = {t.slug for t in templates}
        assert "dragons-new-friend" in slugs
        assert "jungle-coloring-adventure" in slugs

    def test_load_all_formats(self):
        """Test loading all formats from directory."""
        from maistro_catalog import load_all_formats_from_dir  # public re-export

        formats = load_all_formats_from_dir("formats")

        assert (
            len(formats) >= 4
        )  # picture_book, picture_book_landscape, coloring_standard, coloring_premium
        ids = {f.id for f in formats}
        assert "picture_book" in ids
        assert "picture_book_landscape" in ids
        assert "coloring_standard" in ids
        assert "coloring_premium" in ids


class TestProtocolConformance:
    """Tests verifying protocol conformance."""

    def test_product_template_protocol(self):
        """Test that ProductTemplate conforms to protocol."""
        from maistro_catalog.protocols import ProductTemplate as ProductTemplateProtocol

        template = load_template_from_yaml("templates/dragons_new_friend.yaml")
        assert isinstance(template, ProductTemplateProtocol)

    def test_product_format_protocol(self):
        """Test that ProductFormat conforms to protocol."""
        from maistro_catalog.protocols import ProductFormat as ProductFormatProtocol

        format = load_format_from_yaml("formats/picture_book.yaml")
        assert isinstance(format, ProductFormatProtocol)

    def test_widget_manifest_protocol(self):
        """Test that WidgetManifest conforms to protocol."""
        from maistro_catalog.protocols import WidgetManifest as WidgetManifestProtocol

        manifests = create_widget_manifests()
        for m in manifests:
            assert isinstance(m, WidgetManifestProtocol)


class TestCli:
    """Tests for the maistro-catalog console inspector (shell rendering)."""

    def test_cli_lists_templates(self, capsys):
        """`maistro-catalog templates` renders every loaded template."""
        from maistro_catalog.cli import main

        assert main(["templates"]) == 0
        out = capsys.readouterr().out
        assert "dragons-new-friend" in out
        assert "jungle-coloring-adventure" in out

    def test_cli_shows_template_detail(self, capsys):
        """`maistro-catalog template <slug>` renders variables and wizard steps."""
        import json

        from maistro_catalog.cli import main

        assert main(["--json", "template", "dragons-new-friend"]) == 0
        rows = json.loads(capsys.readouterr().out)
        assert len(rows) == 1
        row = rows[0]
        assert row["slug"] == "dragons-new-friend"
        assert any(v["id"] == "child_name" for v in row["variables"])
        assert row["wizard_steps"], "wizard steps render in the shell"

    def test_cli_unknown_template_fails(self, capsys):
        """`maistro-catalog template <missing-slug>` exits non-zero with a reason."""
        from maistro_catalog.cli import main

        assert main(["template", "no-such-template"]) == 1
        assert "no template with slug" in capsys.readouterr().err

    def test_cli_widgets_expose_capability_refs(self, capsys):
        """`maistro-catalog widgets` renders the canonical capability refs."""
        import json

        from maistro_catalog.cli import main

        assert main(["--json", "widgets"]) == 0
        rows = json.loads(capsys.readouterr().out)
        assert {r["widget_id"] for r in rows} == {
            "catalog.product_form",
            "catalog.wizard_step",
            "catalog.catalog_picker",
        }
        assert {r["widget_id"]: r["capabilities"] for r in rows} == {
            "catalog.product_form": ["catalog.product.configure"],
            "catalog.wizard_step": ["catalog.template.wizard_step"],
            "catalog.catalog_picker": ["catalog.browse", "catalog.select"],
        }


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
