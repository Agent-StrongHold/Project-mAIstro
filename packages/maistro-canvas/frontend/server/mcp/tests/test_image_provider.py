import base64
import io
from unittest.mock import patch

import pytest
from PIL import Image
from server.mcp.image_provider import generate_image


def _png_data_url() -> str:
    image = Image.new("RGB", (10, 10), (255, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def test_generate_image_decodes_the_governed_data_url() -> None:
    with patch(
        "server.mcp.image_provider.generate_image_data_url", return_value=_png_data_url()
    ) as governed:
        result = generate_image("a fox", timeout=30)
    assert result.size == (10, 10)
    governed.assert_called_once_with("a fox", timeout=30.0)


def test_generate_image_fails_closed_when_the_server_returns_no_image() -> None:
    with (
        patch(
            "server.mcp.image_provider.generate_image_data_url",
            side_effect=RuntimeError("Canvas image generation returned no image"),
        ),
        pytest.raises(RuntimeError, match="no image"),
    ):
        generate_image("a fox")
