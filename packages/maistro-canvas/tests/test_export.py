"""Canvas structured exporters — SPEC-070426-457b.

HTML export is pure stdlib and always runs. PPTX export needs python-pptx; those
tests skip when it is absent (graceful degradation is itself covered explicitly).
"""

from __future__ import annotations

import sys
import types
import zipfile
from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest

from maistro_canvas.export import (
    _PX_TO_EMU,
    _PX_TO_PT,
    ExporterDependencyError,
    ExportLayer,
    ExportPage,
    ExportText,
    export_html,
    export_pptx,
)

# a 1x1 transparent PNG
_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000d49444154789c6360000002000154a24f5f0000000049454e44ae426082"
)


def _page() -> ExportPage:
    return ExportPage(
        width=1280,
        height=720,
        background_color="#0B0B0B",
        layers=[
            ExportLayer(z_index=0, x=0, y=0, width=1280, height=720, image_png=_PNG),
            ExportLayer(
                z_index=1,
                x=64,
                y=520,
                text=ExportText(
                    content="Hello & <world>", size=48, color="#FFFFFF", alignment="center"
                ),
            ),
        ],
    )


# ─── HTML ────────────────────────────────────────────────────────────────────


def test_html_is_single_file_and_fixed_size() -> None:
    out = export_html(_page())
    assert out.startswith("<!doctype html>")
    assert "width:1280px" in out and "height:720px" in out
    assert "background:#0B0B0B" in out


def test_html_escapes_text_and_keeps_it_as_text() -> None:
    out = export_html(_page())
    assert "Hello &amp; &lt;world&gt;" in out  # escaped, still selectable text (not rasterized)
    assert "text-align:center" in out
    assert "font-size:48px" in out


def test_html_image_layer_becomes_data_uri() -> None:
    out = export_html(_page())
    assert "data:image/png;base64," in out


def test_html_layers_paint_back_to_front_by_z_index() -> None:
    page = ExportPage(
        width=100,
        height=100,
        layers=[
            ExportLayer(z_index=5, text=ExportText(content="TOP")),
            ExportLayer(z_index=1, text=ExportText(content="BOTTOM")),
        ],
    )
    out = export_html(page)
    assert out.index("BOTTOM") < out.index("TOP")  # lower z rendered first (behind)


def test_html_applies_rotation_and_opacity() -> None:
    page = ExportPage(
        width=100,
        height=100,
        layers=[ExportLayer(rotation=30, opacity=0.5, text=ExportText(content="x"))],
    )
    out = export_html(page)
    assert "transform:rotate(30deg)" in out
    assert "opacity:0.5" in out


# ─── PPTX ────────────────────────────────────────────────────────────────────


def test_pptx_is_a_valid_editable_deck() -> None:
    pptx = pytest.importorskip("pptx")
    data = export_pptx([_page(), _page()])
    # a .pptx is a zip (OOXML); text stays as editable text, not a picture
    assert zipfile.is_zipfile(BytesIO(data))
    prs = pptx.Presentation(BytesIO(data))
    assert len(prs.slides) == 2
    texts = [
        run.text
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_text_frame
        for para in shape.text_frame.paragraphs
        for run in para.runs
    ]
    assert any("Hello" in t for t in texts)  # editable text box, not baked into an image


def test_pptx_requires_at_least_one_page() -> None:
    pytest.importorskip("pptx")
    with pytest.raises(ExporterDependencyError):
        export_pptx([])


def test_pptx_missing_dependency_raises_graceful_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """When python-pptx is absent, PPTX export raises a typed error rather than crashing."""
    import builtins

    real_import = builtins.__import__

    def _no_pptx(name: str, *args: object, **kwargs: object) -> object:
        if name == "pptx" or name.startswith("pptx."):
            raise ImportError("no pptx")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_pptx)
    with pytest.raises(ExporterDependencyError):
        export_pptx([_page()])


class TestExportMutationContracts:
    """Mutation-contract tests covering constants, HTML quote-escaping, opacity, and PPTX serialization."""

    def test_constants_defaults_html_quoting_and_opacity_boundaries(self) -> None:
        assert _PX_TO_EMU == 9525
        assert _PX_TO_PT == 0.75

        t_def = ExportText(content="hi")
        assert t_def.size == 48
        l_def = ExportLayer()
        assert (l_def.z_index, l_def.x, l_def.y, l_def.rotation, l_def.opacity) == (
            0,
            0.0,
            0.0,
            0.0,
            1.0,
        )

        # Opacity boundaries: 1.0 omitted, 0.0 emitted, 1.5 emitted (kills != 2.0, != 0.0, < 1.0, <= 1.0)
        html_op1 = export_html(
            ExportPage(width=10, height=10, layers=[ExportLayer(opacity=1.0, text=ExportText("a"))])
        )
        assert "opacity:" not in html_op1
        html_op0 = export_html(
            ExportPage(width=10, height=10, layers=[ExportLayer(opacity=0.0, text=ExportText("a"))])
        )
        assert "opacity:0" in html_op0
        html_op15 = export_html(
            ExportPage(width=10, height=10, layers=[ExportLayer(opacity=1.5, text=ExportText("a"))])
        )
        assert "opacity:1.5" in html_op15

        # quote=True escaping on all 6 html.escape call sites (src, font, color, weight, alignment, background)
        quoted_page = ExportPage(
            width=100,
            height=50,
            background_color='#"bg',
            layers=[
                ExportLayer(image_src='https://x.test/"img.png'),
                ExportLayer(
                    text=ExportText(
                        content="hi",
                        font='A"Font',
                        color='#"111',
                        weight='b"old',
                        alignment='l"eft',
                    )
                ),
                ExportLayer(),  # empty layer -> ""
            ],
        )
        out = export_html(quoted_page)
        assert "background:#&quot;bg;" in out
        assert 'src="https://x.test/&quot;img.png"' in out
        assert "font-family:A&quot;Font;" in out
        assert "color:#&quot;111;" in out
        assert "font-weight:b&quot;old;" in out
        assert "text-align:l&quot;eft" in out

    def _install_stub_pptx(self, monkeypatch: pytest.MonkeyPatch, recorded_prs: list[Any]) -> None:
        class _FakeEmu(int):
            pass

        class _FakePt(float):
            pass

        class _FakeRGB:
            @staticmethod
            def from_string(s: str) -> str:
                return f"RGB:{s}"

        class _FakeAlign:
            LEFT = "LEFT"
            CENTER = "CENTER"
            RIGHT = "RIGHT"

        class _FakeFont:
            def __init__(self) -> None:
                self.size: Any = None
                self.bold: Any = None
                self.name: Any = None
                self.color = SimpleNamespace(rgb=None)

        class _FakeRun:
            def __init__(self) -> None:
                self.text: str = ""
                self.font = _FakeFont()

        class _FakeParagraph:
            def __init__(self) -> None:
                self.alignment: Any = None
                self.runs: list[_FakeRun] = []

            def add_run(self) -> _FakeRun:
                r = _FakeRun()
                self.runs.append(r)
                return r

        class _FakeShapes:
            def __init__(self) -> None:
                self.pictures: list[tuple[bytes, Any, Any, Any, Any]] = []
                self.textboxes: list[tuple[Any, Any, Any, Any, list[_FakeParagraph]]] = []

            def add_picture(
                self, stream: BytesIO, left: Any, top: Any, width: Any, height: Any
            ) -> None:
                self.pictures.append((stream.read(), left, top, width, height))

            def add_textbox(self, left: Any, top: Any, width: Any, height: Any) -> Any:
                # Two paragraphs so paragraphs[0] != paragraphs[-1] and paragraphs[1]
                paras = [_FakeParagraph(), _FakeParagraph()]
                self.textboxes.append((left, top, width, height, paras))
                return SimpleNamespace(text_frame=SimpleNamespace(paragraphs=paras))

        class _FakeSlide:
            def __init__(self, layout: str) -> None:
                self.layout = layout
                self.solid_called = False
                fill = SimpleNamespace(
                    solid=lambda: setattr(self, "solid_called", True),
                    fore_color=SimpleNamespace(rgb=None),
                )
                self.background = SimpleNamespace(fill=fill)
                self.shapes = _FakeShapes()

        class _FakeSlides:
            def __init__(self) -> None:
                self.items: list[_FakeSlide] = []

            def add_slide(self, layout: str) -> _FakeSlide:
                s = _FakeSlide(layout)
                self.items.append(s)
                return s

        class _FakePresentation:
            def __init__(self) -> None:
                self.slide_width: Any = None
                self.slide_height: Any = None
                self.slide_layouts = [f"LAYOUT_{i}" for i in range(8)]
                self.slides = _FakeSlides()
                recorded_prs.append(self)

            def save(self, buf: BytesIO) -> None:
                buf.write(b"FAKE-PPTX-BYTES")

        mod_pptx = types.ModuleType("pptx")
        mod_pptx.Presentation = _FakePresentation  # type: ignore[attr-defined]
        mod_dml = types.ModuleType("pptx.dml")
        mod_color = types.ModuleType("pptx.dml.color")
        mod_color.RGBColor = _FakeRGB  # type: ignore[attr-defined]
        mod_enum = types.ModuleType("pptx.enum")
        mod_text = types.ModuleType("pptx.enum.text")
        mod_text.PP_ALIGN = _FakeAlign  # type: ignore[attr-defined]
        mod_util = types.ModuleType("pptx.util")
        mod_util.Emu = _FakeEmu  # type: ignore[attr-defined]
        mod_util.Pt = _FakePt  # type: ignore[attr-defined]

        for name, mod in [
            ("pptx", mod_pptx),
            ("pptx.dml", mod_dml),
            ("pptx.dml.color", mod_color),
            ("pptx.enum", mod_enum),
            ("pptx.enum.text", mod_text),
            ("pptx.util", mod_util),
        ]:
            monkeypatch.setitem(sys.modules, name, mod)

    def test_export_pptx_full_serialization_contract_with_stub_pptx(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded_prs: list[Any] = []
        self._install_stub_pptx(monkeypatch, recorded_prs)

        # Empty pages raises ExporterDependencyError (kills `if not pages:` mutants)
        with pytest.raises(ExporterDependencyError, match="at least one page"):
            export_pptx([])

        # Two pages with distinct sizes (kills pages[0] -> pages[1] / pages[-1])
        p0 = ExportPage(
            width=100,
            height=50,
            background_color="#102030",
            layers=[
                ExportLayer(z_index=1, x=10, y=20, width=30, height=40, image_png=_PNG),
                ExportLayer(
                    z_index=2,
                    x=5,
                    y=7,
                    width=None,
                    height=None,
                    text=ExportText(
                        content="bold-auto",
                        font="Inter",
                        size=16,
                        color="#112233",
                        weight=b"bold".decode("ascii"),  # non-interned kills `==` -> `is`
                        alignment="center",
                    ),
                ),
                ExportLayer(
                    z_index=3,
                    x=3,
                    y=4,
                    width=50,
                    height=25,
                    text=ExportText(
                        content="lt-bold",
                        size=12,
                        color="#445566",
                        weight="alpha",  # < "bold" kills <, <=, !=, is not
                        alignment="right",
                    ),
                ),
                ExportLayer(
                    z_index=4,
                    x=2,
                    y=3,
                    text=ExportText(
                        content="gt-bold",
                        size=10,
                        weight="normal",  # > "bold" kills >, >=
                        alignment="unknown",
                    ),
                ),
                ExportLayer(z_index=5),  # empty layer skipped (kills `elif layer.text is None:`)
            ],
        )
        p1 = ExportPage(width=200, height=80, background_color="#AABBCC", layers=[])

        out = export_pptx([p0, p1])
        assert out == b"FAKE-PPTX-BYTES"
        prs = recorded_prs[-1]
        assert prs.slide_width == 100 * 9525
        assert prs.slide_height == 50 * 9525
        assert len(prs.slides.items) == 2
        s0, s1 = prs.slides.items
        assert s0.layout == "LAYOUT_6"
        assert s1.layout == "LAYOUT_6"
        assert s0.solid_called and s0.background.fill.fore_color.rgb == "RGB:102030"
        assert s1.solid_called and s1.background.fill.fore_color.rgb == "RGB:AABBCC"

        # Picture layer exact EMU coords & dimensions
        assert len(s0.shapes.pictures) == 1
        pic_bytes, pl, pt, pw, ph = s0.shapes.pictures[0]
        assert pic_bytes == _PNG
        assert (pl, pt, pw, ph) == (10 * 9525, 20 * 9525, 30 * 9525, 40 * 9525)

        # Textboxes exact EMU dimensions, paragraph[0] usage, font size/bold/name/color/align
        assert len(s0.shapes.textboxes) == 3
        tb0, tb1, tb2 = s0.shapes.textboxes
        assert tb0[:4] == (5 * 9525, 7 * 9525, 100 * 9525, 16 * 2 * 9525)
        p0_para = tb0[4][0]
        assert len(tb0[4][1].runs) == 0  # must use paragraphs[0], NOT paragraphs[1]/[-1]
        assert p0_para.alignment == "CENTER"
        r0 = p0_para.runs[0]
        assert r0.text == "bold-auto"
        assert r0.font.size == pytest.approx(16 * 0.75)
        assert r0.font.bold is True
        assert r0.font.name == "Inter"
        assert r0.font.color.rgb == "RGB:112233"

        assert tb1[:4] == (3 * 9525, 4 * 9525, 50 * 9525, 25 * 9525)
        assert tb1[4][0].alignment == "RIGHT"
        assert tb1[4][0].runs[0].font.bold is False

        assert tb2[4][0].alignment == "LEFT"
        assert tb2[4][0].runs[0].font.bold is False
