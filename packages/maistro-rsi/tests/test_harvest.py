"""Stage 4 (ADR-070126-6386): harvest a session's promotions into grouped PRs.

A session promotes N commits onto the in-container rsi-baseline; each commit
edits one target file. Harvest groups them by file (one focused PR per file
edited), names a safe branch per group, and produces PR title/body — the pure
logic here; the git/gh orchestration lives in tools/harvest_rsi_prs.sh.
"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError

import pytest

from maistro_rsi.harvest import (
    PromotedPatch,
    _gate_evidence_lines,
    _merge_group_evidence,
    _project_gates,
    _provenance_suffix,
    _state_rank,
    _unevidenced_lines,
    branch_slug,
    group_by_file,
    manifest_records,
    pr_body,
    pr_title,
)


def _p(patch_file: str, file: str, subject: str = "RSI improvement") -> PromotedPatch:
    return PromotedPatch(patch_file=patch_file, file=file, subject=subject)


@pytest.mark.ac("ADR-070126-6386/persist")
def test_group_by_file_one_group_per_file() -> None:
    patches = [
        _p("0001.patch", "packages/maistro-evolve/src/maistro_evolve/serialize.py"),
        _p("0002.patch", "packages/maistro-evolve/src/maistro_evolve/audit.py"),
        _p("0003.patch", "packages/maistro-evolve/src/maistro_evolve/serialize.py"),
    ]
    groups = group_by_file(patches)
    assert set(groups) == {
        "packages/maistro-evolve/src/maistro_evolve/serialize.py",
        "packages/maistro-evolve/src/maistro_evolve/audit.py",
    }
    # serialize.py accumulates both its patches, in order.
    assert [p.patch_file for p in groups[patches[0].file]] == ["0001.patch", "0003.patch"]


def test_group_preserves_patch_order_within_file() -> None:
    patches = [_p("0005.patch", "a.py"), _p("0002.patch", "a.py"), _p("0009.patch", "a.py")]
    assert [p.patch_file for p in group_by_file(patches)["a.py"]] == [
        "0005.patch",
        "0002.patch",
        "0009.patch",
    ]


@pytest.mark.ac("ADR-070126-6386/persist")
def test_branch_slug_is_a_safe_ref() -> None:
    slug = branch_slug("packages/maistro-evolve/src/maistro_evolve/serialize.py", "sess1")
    assert slug.startswith("rsi/sess1/")
    # No path separators, no .py, only ref-safe characters.
    assert "/" not in slug[len("rsi/sess1/") :]
    assert ".py" not in slug
    assert all(c.isalnum() or c in "-/" for c in slug)


def test_branch_slug_distinct_files_distinct_slugs() -> None:
    a = branch_slug("pkg/a/mod.py", "s")
    b = branch_slug("pkg/b/mod.py", "s")
    assert a != b  # same basename, different path ⇒ different slug


def test_pr_title_and_body_name_the_file_and_count() -> None:
    patches = [_p("1.patch", "pkg/x.py", "RSI cycle 1: add docstring")]
    title = pr_title("pkg/x.py", patches)
    body = pr_body("pkg/x.py", patches)
    assert "pkg/x.py" in title
    assert "add docstring" in body and "pkg/x.py" in body


def test_manifest_records_roundtrip(tmp_path) -> None:
    # Mirrors the production read path in maistro_rsi.__main__._harvest: the
    # manifest is read and parsed once (Warden-scanned in production) and the
    # admitted value is projected through manifest_records; the module
    # deliberately exposes no re-reading load_manifest helper (TOCTOU).
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            [
                {"patch_file": "0001.patch", "file": "a.py", "subject": "s1"},
                {"patch_file": "0002.patch", "file": "b.py", "subject": "s2"},
            ]
        ),
        encoding="utf-8",
    )
    value = json.loads(manifest.read_text(encoding="utf-8"))
    patches = manifest_records(value)
    assert patches == [
        PromotedPatch("0001.patch", "a.py", "s1"),
        PromotedPatch("0002.patch", "b.py", "s2"),
    ]


def test_harvest_mutation_contracts() -> None:
    # L33 frozen=True dataclass
    p = PromotedPatch("0001.patch", "a.py", "s1")
    with pytest.raises(FrozenInstanceError):
        p.subject = "mutated"  # type: ignore[misc]

    # L66 exact .py stripping vs non-.py preservation
    assert branch_slug("pkg/mod.py", "s") == "rsi/s/pkg-mod"
    assert branch_slug("pkg/mod.txt", "s") == "rsi/s/pkg-mod-txt"

    # L73 exact singular vs plural for n=0, 1, 2
    assert pr_title("a.py", []) == "RSI: 0 improvements to a.py"
    assert pr_title("a.py", [_p("1.patch", "a.py")]) == "RSI: 1 improvement to a.py"
    assert (
        pr_title("a.py", [_p("1.patch", "a.py"), _p("2.patch", "a.py")])
        == "RSI: 2 improvements to a.py"
    )

    # L192-L200 exact _state_rank values with fresh non-interned strings + boundary strings
    s_not_run = "".join(["not", "_run"])
    s_failed = "".join(["fail", "ed"])
    s_unavail = "".join(["un", "available"])
    s_passed = "".join(["pass", "ed"])
    assert _state_rank(s_not_run) == 0
    assert _state_rank(s_failed) == 1
    assert _state_rank(s_unavail) == 2
    assert _state_rank(s_passed) == 3
    assert _state_rank("aaa") == 4
    assert _state_rank("mmm") == 4
    assert _state_rank("zzz") == 4

    # L205-L217 _provenance_suffix
    assert _provenance_suffix({"provenance": "not-a-dict"}) == ""
    assert _provenance_suffix({"provenance": {}}) == ""
    assert (
        _provenance_suffix(
            {
                "provenance": {
                    "tool_version": "",
                    "exit_status": 0,
                    "output_digest": "sha256:0123456789abcdef",
                }
            }
        )
        == " (exit 0, output sha256:0123456789ab)"
    )
    assert (
        _provenance_suffix(
            {
                "provenance": {
                    "tool_version": "1.2",
                    "exit_status": None,
                    "output_digest": "",
                }
            }
        )
        == " (tool 1.2)"
    )
    assert _provenance_suffix({"provenance": {"output_digest": 12345}}) == ""

    # L231 _project_gates fail-closed non-bool handling
    assert _project_gates({"gates": {"ok": True, "bad": False, "str_true": "true", "num": 1}}) == {
        "ok": True,
        "bad": False,
        "str_true": False,
        "num": False,
    }

    # L123-L141 _merge_group_evidence: order, worst-state wins, tie keeps first, gates fallback
    order, merged = _merge_group_evidence(
        [
            PromotedPatch(
                "1.patch",
                "a.py",
                gates={"g_ev": False, "g_pass": True, "g_fail": False},
                gate_evidence={
                    "g_ev": {"state": s_passed, "tag": "first-pass"},
                    "g_tie": {"state": s_failed, "tag": "first-fail"},
                    "g_stay": {"state": s_not_run, "tag": "first-notrun"},
                },
            ),
            PromotedPatch(
                "2.patch",
                "a.py",
                gates={"g_ev": True},
                gate_evidence={
                    "g_ev": {"state": s_failed, "tag": "second-fail"},
                    "g_tie": {"state": s_failed, "tag": "second-fail"},
                    "g_stay": {"state": s_passed, "tag": "second-pass"},
                },
            ),
        ]
    )
    assert order == ["g_ev", "g_tie", "g_stay", "g_pass", "g_fail"]
    assert merged["g_ev"]["state"] == "failed"
    assert merged["g_ev"]["tag"] == "second-fail"
    assert merged["g_tie"]["tag"] == "first-fail"
    assert merged["g_stay"]["state"] == "not_run"
    assert merged["g_stay"]["tag"] == "first-notrun"
    assert merged["g_pass"] == {"state": "passed", "passed": True}
    assert merged["g_fail"] == {"state": "failed", "passed": False}

    # L151/L155/L158/L161/L164 _gate_evidence_lines for all states + fresh non-interned strings + bounds
    assert _gate_evidence_lines([PromotedPatch("1.patch", "a.py")]) == []
    ev_lines_gates_only = _gate_evidence_lines(
        [PromotedPatch("1.patch", "a.py", gates={"ruff": True})]
    )
    assert ev_lines_gates_only == ["- ruff: passed"]
    ev_lines_all = _gate_evidence_lines(
        [
            PromotedPatch(
                "1.patch",
                "a.py",
                gate_evidence={
                    "p": {"state": s_passed, "provenance": {"tool_version": "0.1"}},
                    "n": {"state": s_not_run, "reason": "skipped"},
                    "u": {"state": s_unavail, "reason": "missing"},
                    "f": {"state": s_failed, "provenance": {"exit_status": 2}},
                    "lo": {"state": "aaa"},
                    "hi": {"state": "zzz"},
                },
            )
        ]
    )
    assert ev_lines_all == [
        "- p: passed (tool 0.1)",
        "- n: NOT RUN — blocking (skipped)",
        "- u: unavailable — not executed (missing)",
        "- f: FAILED (exit 2)",
        "- lo: FAILED",
        "- hi: FAILED",
    ]

    # L98/L180/L182 pr_body & _unevidenced_lines
    empty_body = pr_body("a.py", [PromotedPatch("1.patch", "a.py", subject="s1")])
    assert "No recorded gate evidence on any promotion in this group" in empty_body
    mixed_patches = [
        PromotedPatch("1.patch", "a.py", subject="ev", gates={"ruff": True}),
        PromotedPatch("2.patch", "a.py", subject="", gates={}, gate_evidence=None),
        PromotedPatch("3.patch", "a.py", subject="leg", gates={}, gate_evidence=None),
        PromotedPatch("4.patch", "a.py", subject="empty-ev", gates={}, gate_evidence={}),
    ]
    assert _unevidenced_lines(mixed_patches) == [
        "- 2.patch: no recorded gate evidence — unverified",
        "- leg: no recorded gate evidence — unverified",
    ]
    mixed_body = pr_body("a.py", mixed_patches)
    assert "- ruff: passed" in mixed_body
    assert "- 2.patch: no recorded gate evidence — unverified" in mixed_body
    assert "- leg: no recorded gate evidence — unverified" in mixed_body
    assert "No recorded gate evidence on any promotion" not in mixed_body
