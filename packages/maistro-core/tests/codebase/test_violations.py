"""Behavioral tests for check_structural_violations."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro.codebase.index import InMemoryCodeStructureIndex
from maistro.codebase.types import CodeClass, CodeImport, CodeModule, CodeStructureReport
from maistro.codebase.violations import check_structural_violations
from maistro.types.feedback import ClaimProvenance, Severity, ViolationCategory

FIXTURES_ROOT = Path(__file__).parent / "fixtures"


def test_none_report_yields_no_findings() -> None:
    assert check_structural_violations(None) == []


@pytest.mark.asyncio
async def test_bad_impl_flagged_as_di_violation() -> None:
    report = await InMemoryCodeStructureIndex().build(str(FIXTURES_ROOT))
    findings = check_structural_violations(report)
    di_findings = [f for f in findings if f.category is ViolationCategory.DI_VIOLATION]
    assert len(di_findings) == 1
    finding = di_findings[0]
    assert finding.severity is Severity.CRITICAL
    assert finding.provenance is ClaimProvenance.EXTRACTED
    assert "impls.bad_impl" in finding.file_path or "bad_impl" in finding.file_path


@pytest.mark.asyncio
async def test_good_impl_alone_has_no_di_violation() -> None:
    report = await InMemoryCodeStructureIndex().build(str(FIXTURES_ROOT))
    good_only = CodeStructureReport(
        root_path=report.root_path,
        modules=tuple(m for m in report.modules if m.module_path != "impls.bad_impl"),
    )
    findings = check_structural_violations(good_only)
    assert findings == []


def test_mutual_import_flagged_as_circular_import() -> None:
    mod_a = CodeModule(
        module_path="a",
        file_path="a.py",
        imports=(CodeImport(module="b", names=("thing",), line_number=1),),
    )
    mod_b = CodeModule(
        module_path="b",
        file_path="b.py",
        imports=(CodeImport(module="a", names=("other",), line_number=1),),
    )
    report = CodeStructureReport(root_path="/fake", modules=(mod_a, mod_b))
    findings = check_structural_violations(report)
    circular = [f for f in findings if f.category is ViolationCategory.CIRCULAR_IMPORT]
    assert len(circular) == 1
    assert circular[0].severity is Severity.HIGH
    assert circular[0].provenance is ClaimProvenance.EXTRACTED


def test_no_cycle_yields_no_circular_import_finding() -> None:
    mod_a = CodeModule(
        module_path="a",
        file_path="a.py",
        imports=(CodeImport(module="b", names=("thing",), line_number=1),),
    )
    mod_b = CodeModule(module_path="b", file_path="b.py")
    report = CodeStructureReport(root_path="/fake", modules=(mod_a, mod_b))
    findings = check_structural_violations(report)
    assert [f for f in findings if f.category is ViolationCategory.CIRCULAR_IMPORT] == []


def test_violations_mutation_contracts() -> None:
    # L37/L44/L45/L47: exempt module first, non-protocol name first, protocol-class hit first,
    # target module with classes ordered <, ==, > around target name, non-interned imported name
    proto_mod = CodeModule(
        module_path="pkg.protocols.store",
        file_path="pkg/protocols/store.py",
        classes=(
            CodeClass(name="MidStore", line_number=1, is_protocol=True),
            CodeClass(name="SecondStore", line_number=2, is_protocol=True),
        ),
        imports=(CodeImport(module="pkg.impl", names=("MidStore",), line_number=3),),
    )
    target_mod = CodeModule(
        module_path="pkg.impl",
        file_path="pkg/impl.py",
        classes=(
            CodeClass(name="AlphaStore", line_number=1, is_protocol=False),
            CodeClass(name="MidStore", line_number=2, is_protocol=False),
            CodeClass(name="ZetaStore", line_number=3, is_protocol=False),
            CodeClass(name="SecondStore", line_number=4, is_protocol=True),
        ),
    )
    second_target = CodeModule(
        module_path="pkg.impl2",
        file_path="pkg/impl2.py",
        classes=(CodeClass(name="SecondStore", line_number=1, is_protocol=False),),
    )
    non_interned_mid = "".join(["Mid", "Store"])
    caller_mod = CodeModule(
        module_path="pkg.consumer",
        file_path="pkg/consumer.py",
        imports=(
            # L44 continue->break: "Unrelated" is not in protocol_names; "MidStore" follows
            # L47 continue->break: "SecondStore" is_protocol=True in target_mod; non_interned_mid follows
            CodeImport(
                module="pkg.impl",
                names=("Unrelated", "SecondStore", non_interned_mid),
                line_number=10,
            ),
            CodeImport(module="pkg.impl2", names=("SecondStore",), line_number=11),
        ),
    )
    # Put exempt proto_mod BEFORE caller_mod to kill L37 continue->break
    di_report = CodeStructureReport(
        root_path="/fake",
        modules=(proto_mod, target_mod, second_target, caller_mod),
    )
    di_findings = [
        f
        for f in check_structural_violations(di_report)
        if f.category is ViolationCategory.DI_VIOLATION
    ]
    assert len(di_findings) == 2
    assert any("MidStore" in f.description for f in di_findings)
    assert any("SecondStore" in f.description for f in di_findings)

    # L92 (file_path non-empty) + L101 (Eq_Gt / Eq_NotEq): exact back-edge module "b.py"
    c_a = CodeModule(
        module_path="a",
        file_path="a.py",
        imports=(CodeImport(module="b", names=("x",), line_number=1),),
    )
    c_b = CodeModule(
        module_path="b",
        file_path="b.py",
        imports=(CodeImport(module="a", names=("y",), line_number=1),),
    )
    c_findings = check_structural_violations(
        CodeStructureReport(root_path="/fake", modules=(c_a, c_b))
    )
    assert len(c_findings) == 1
    assert c_findings[0].file_path == "b.py"
    assert "a -> b -> a" in c_findings[0].description

    # L82 (color[dep] == 1 -> >= 1) + L103 (color[name] = 2 -> 1): diamond DAG must report ZERO cycles!
    diamond = CodeStructureReport(
        root_path="/fake",
        modules=(
            CodeModule(
                module_path="d_a",
                file_path="d_a.py",
                imports=(
                    CodeImport(module="d_b", names=("x",), line_number=1),
                    CodeImport(module="d_c", names=("x",), line_number=2),
                ),
            ),
            CodeModule(
                module_path="d_b",
                file_path="d_b.py",
                imports=(CodeImport(module="d_d", names=("x",), line_number=1),),
            ),
            CodeModule(
                module_path="d_c",
                file_path="d_c.py",
                imports=(CodeImport(module="d_d", names=("x",), line_number=1),),
            ),
            CodeModule(module_path="d_d", file_path="d_d.py"),
        ),
    )
    assert check_structural_violations(diamond) == []

    # L101 (elif color[dep] == 0 -> >= 0): chord cycle u->v->w->u plus u->w;
    # run across multiple node names so deterministic regardless of set hash order!
    chord_counts = []
    for idx in range(12):
        u, v, w = f"u_{idx}", f"v_{idx}", f"w_{idx}"
        chord_report = CodeStructureReport(
            root_path="/fake",
            modules=(
                CodeModule(
                    module_path=u,
                    file_path=f"{u}.py",
                    imports=(
                        CodeImport(module=v, names=("x",), line_number=1),
                        CodeImport(module=w, names=("x",), line_number=2),
                    ),
                ),
                CodeModule(
                    module_path=v,
                    file_path=f"{v}.py",
                    imports=(CodeImport(module=w, names=("x",), line_number=1),),
                ),
                CodeModule(
                    module_path=w,
                    file_path=f"{w}.py",
                    imports=(CodeImport(module=u, names=("x",), line_number=1),),
                ),
            ),
        )
        chord_counts.append(len(check_structural_violations(chord_report)))
    # Under original DFS, whichever of v or w is explored first, at least one of the 12 cases
    # explores v first and skips w (count == 1), whereas L101 >= 0 finds BOTH cycles (count == 2) in ALL 12!
    assert min(chord_counts) == 1

    # L81 (if dep not in color: continue -> break): cycles mixed with many external deps
    ext_mods = []
    for idx in range(10):
        exts = tuple(
            CodeImport(module=f"ext_{idx}_{j}", names=("z",), line_number=j + 1) for j in range(15)
        )
        ext_mods.append(
            CodeModule(
                module_path=f"ca_{idx}",
                file_path=f"ca_{idx}.py",
                imports=(*exts, CodeImport(module=f"cb_{idx}", names=("x",), line_number=99)),
            )
        )
        ext_mods.append(
            CodeModule(
                module_path=f"cb_{idx}",
                file_path=f"cb_{idx}.py",
                imports=(*exts, CodeImport(module=f"ca_{idx}", names=("y",), line_number=99)),
            )
        )
    ext_findings = check_structural_violations(
        CodeStructureReport(root_path="/fake", modules=tuple(ext_mods))
    )
    assert len(ext_findings) == 10
