"""Behavioral tests for InMemoryCodeStructureIndex.build() against a real fixture tree."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro.codebase.index import InMemoryCodeStructureIndex

FIXTURES_ROOT = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_build_discovers_all_fixture_modules() -> None:
    report = await InMemoryCodeStructureIndex().build(str(FIXTURES_ROOT))
    module_paths = {mod.module_path for mod in report.modules}
    assert module_paths == {
        "protocols.storage",
        "impls.concrete_store",
        "impls.good_impl",
        "impls.bad_impl",
    }


@pytest.mark.asyncio
async def test_build_marks_protocol_class() -> None:
    report = await InMemoryCodeStructureIndex().build(str(FIXTURES_ROOT))
    protocol_names = {cls.name for _, cls in report.protocol_classes()}
    assert protocol_names == {"Store"}


@pytest.mark.asyncio
async def test_build_captures_bad_impl_import_of_concrete_class() -> None:
    report = await InMemoryCodeStructureIndex().build(str(FIXTURES_ROOT))
    bad_impl = report.module("impls.bad_impl")
    assert bad_impl is not None
    assert any(
        imp.module == "impls.concrete_store" and "Store" in imp.names for imp in bad_impl.imports
    )


@pytest.mark.asyncio
async def test_modules_importing_finds_consumers_of_concrete_store() -> None:
    report = await InMemoryCodeStructureIndex().build(str(FIXTURES_ROOT))
    consumers = {mod.module_path for mod in report.modules_importing("impls.concrete_store")}
    assert consumers == {"impls.bad_impl"}


@pytest.mark.asyncio
async def test_build_strips_init_preserves_lex_smaller_stems_and_continues_past_skipped_dirs(
    tmp_path: Path,
) -> None:
    # 4-level __init__.py kills every index/slice/not/is mutant on _module_path_for
    pkg = tmp_path / "a" / "b" / "c"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("x = 1\n", encoding="utf-8")
    # Stem lexicographically < "__init__" ("AAA" < "__init__") kills Eq_Lt and Eq_LtE
    (pkg / "AAA.py").write_text("y = 2\n", encoding="utf-8")
    # Skipped dir sorts BEFORE "z_real.py" ('.' < 'z') -> kills continue->break on L30
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "ignored.py").write_text("z = 3\n", encoding="utf-8")
    (tmp_path / "z_real.py").write_text("w = 4\n", encoding="utf-8")

    report = await InMemoryCodeStructureIndex().build(str(tmp_path))
    assert {m.module_path for m in report.modules} == {"a.b.c", "a.b.c.AAA", "z_real"}
