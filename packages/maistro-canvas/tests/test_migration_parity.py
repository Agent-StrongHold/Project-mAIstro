"""Canvas domain state survives retry and upgrade without a job lifecycle."""

from __future__ import annotations

from maistro_canvas.types import BookLayer


def test_layer_retry_and_upgrade_preserve_canvas_domain_state_and_image_history() -> None:
    """Lifecycle convergence must not flatten Canvas' version-history semantics."""

    original = BookLayer(
        name="hero",
        layer_type="character",
        image_url="images/hero-v1.png",
        prompt="hero looking left",
        z_index=4,
        visible=True,
        quality="draft",
        history=["images/hero-v0.png"],
        slot={"x": 0.35, "y": 0.62, "width": 0.4, "height": 0.7},
        pose={"body": "three-quarter", "gaze": "left"},
        face_mask="masks/hero-face.png",
        head_region={"x": 0.2, "y": 0.08, "width": 0.22, "height": 0.2},
    )

    retried = original.retry("images/hero-v2.png")
    upgraded = retried.upgrade("images/hero-final.png")

    assert original.image_url == "images/hero-v1.png"
    assert original.history == ["images/hero-v0.png"]

    assert retried.image_url == "images/hero-v2.png"
    assert retried.history == ["images/hero-v0.png", "images/hero-v1.png"]
    assert retried.quality == "draft"

    assert upgraded.image_url == "images/hero-final.png"
    assert upgraded.history == [
        "images/hero-v0.png",
        "images/hero-v1.png",
        "images/hero-v2.png",
    ]
    assert upgraded.quality == "final"

    for layer in (retried, upgraded):
        assert layer.name == original.name
        assert layer.layer_type == original.layer_type
        assert layer.prompt == original.prompt
        assert layer.z_index == original.z_index
        assert layer.visible == original.visible
        assert layer.slot == original.slot
        assert layer.pose == original.pose
        assert layer.face_mask == original.face_mask
        assert layer.head_region == original.head_region
