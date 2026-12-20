"""Logic tests for the architecture-fit judge (retrieval + head-to-head).

The LLM is stubbed, so these exercise JSON extraction, related-doc expansion,
and verdict parsing without a gateway.
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

import maistro_evolve.architecture_fit as af


def _doc(doc_id: str, related: list[str] | None = None) -> af.DocRef:
    return af.DocRef(
        id=doc_id,
        title=f"title {doc_id}",
        kind="adr",
        status="Accepted",
        path=Path("x"),
        related=related or [],
        body=f"body of {doc_id}",
    )


def test_extract_json_variants() -> None:
    assert af._extract_json('```json\n["ADR-1"]\n```') == ["ADR-1"]
    assert af._extract_json('sure thing: {"winner": "A"}') == {"winner": "A"}
    assert af._extract_json("no json at all") is None


def test_select_relevant_pulls_in_related() -> None:
    corpus = [_doc("ADR-1", related=["maistro-engine#ADR-2"]), _doc("ADR-2"), _doc("ADR-3")]

    async def stub(messages, **kw):
        return '["ADR-1"]'

    got = asyncio.run(af.select_relevant("change", corpus, stub))
    assert {d.id for d in got} == {"ADR-1", "ADR-2"}  # primary + its related


def test_select_relevant_handles_non_list() -> None:
    async def stub(messages, **kw):
        return "the model rambled and returned no array"

    assert asyncio.run(af.select_relevant("change", [_doc("ADR-1")], stub)) == []


def test_judge_parses_verdict() -> None:
    async def stub(messages, **kw):
        return '{"winner": "A", "cited": ["ADR-1"], "rationale": "fits ADR-1", "confidence": 0.9}'

    v = asyncio.run(af.judge_architecture_fit("c", "a", "b", [_doc("ADR-1")], stub))
    assert v.winner == "A"
    assert v.cited == ["ADR-1"]
    assert v.confidence == 0.9


def test_judge_handles_unparseable() -> None:
    async def stub(messages, **kw):
        return "no verdict here"

    v = asyncio.run(af.judge_architecture_fit("c", "a", "b", [], stub))
    assert v.winner == "tie"
    assert v.confidence == 0.0


def test_architecture_fit_mutation_contracts(tmp_path: Path) -> None:
    """Pin _parse_doc, load_corpus, _extract_json fallbacks, select_relevant & judge kwargs/slices."""
    kw = inspect.Parameter.KEYWORD_ONLY
    sr_params = inspect.signature(af.select_relevant).parameters
    assert sr_params["k"].kind is kw and sr_params["k"].default == 6
    assert sr_params["max_tokens"].default == 1500

    jf_params = inspect.signature(af.judge_architecture_fit).parameters
    assert jf_params["doc_char_budget"].kind is kw and jf_params["doc_char_budget"].default == 1500
    assert jf_params["max_docs"].default == 6
    assert jf_params["max_tokens"].default == 2500

    # _parse_doc edge cases: missing file (OSError), no frontmatter, single --- (len<3),
    # bad YAML, non-dict YAML, missing id, non-list related, valid doc with "---" in body
    assert af._parse_doc(tmp_path / "missing.md") is None
    adr_dir = tmp_path / "docs" / "adr"
    spec_dir = tmp_path / "docs" / "specs"
    adr_dir.mkdir(parents=True)
    spec_dir.mkdir(parents=True)

    (adr_dir / "01_no_fm.md").write_text("# plain markdown\n", encoding="utf-8")
    (adr_dir / "02_unclosed.md").write_text("---\nid: ADR-BAD\n", encoding="utf-8")
    (adr_dir / "03_bad_yaml.md").write_text("---\nid: [unclosed\n---\nbody\n", encoding="utf-8")
    (adr_dir / "04_list_yaml.md").write_text("---\n- a\n- b\n---\nbody\n", encoding="utf-8")
    (adr_dir / "05_no_id.md").write_text("---\ntitle: No ID\n---\nbody\n", encoding="utf-8")
    (adr_dir / "06_empty_fm.md").write_text("---\n\n---\nbody\n", encoding="utf-8")
    (adr_dir / "07_valid.md").write_text(
        "---\nid: ADR-10\ntitle: T10\nkind: adr\nstatus: Accepted\nrelated:\n  - ADR-20\n---\n  hello --- world  \n",
        encoding="utf-8",
    )
    (spec_dir / "08_nonlist_rel.md").write_text(
        "---\nid: SPEC-20\ntitle: S20\nkind: spec\nstatus: Draft\nrelated: scalar-not-list\n---\nbody20\n",
        encoding="utf-8",
    )

    docs = af.load_corpus(tmp_path)
    assert [d.id for d in docs] == ["ADR-10", "SPEC-20"]
    assert docs[0].related == ["ADR-20"]
    assert docs[0].body == "hello --- world"
    assert docs[1].related == []

    # _extract_json: invalid fenced JSON falls through to raw {...} match (L98, L99 continue)
    assert af._extract_json('```json\nnot valid\n```\nthen {"winner": "B"}') == {"winner": "B"}
    # L97 group(1) vs group(0): two fenced JSON blocks fail greedy raw pattern, so fenced group(1) must win
    assert af._extract_json('```json\n{"ok": 1}\n```\n```json\n{"ok": 2}\n```') == {"ok": 1}

    # select_relevant: unknown ID continues (L130), related without '#' uses [-1] (L133),
    # related unknown ID skipped (L134 and->or), default k & max_tokens sent
    seen_kw: list[dict[str, object]] = []
    seen_prompts: list[str] = []

    async def _sr_stub(messages: list[dict[str, str]], **kwargs: object) -> str:
        seen_kw.append(kwargs)
        seen_prompts.append(messages[0]["content"])
        return '["MISSING", "ADR-1"]'

    corpus = [
        _doc("ADR-1", related=["ADR-2", "UNKNOWN"]),
        _doc("ADR-2"),
    ]
    got = asyncio.run(af.select_relevant("change", corpus, _sr_stub))
    assert [d.id for d in got] == ["ADR-1", "ADR-2"]
    assert seen_kw[-1] == {"max_tokens": 1500}
    assert "up to 6 ids" in seen_prompts[-1]

    # judge_architecture_fit: long unparseable resp sliced at [:200] (L184),
    # missing/None confidence defaults to 0.0 (L191), doc_char_budget & max_docs & max_tokens
    long_bad = "x" * 250
    seen_judge_prompts: list[str] = []
    seen_judge_kw: list[dict[str, object]] = []

    async def _bad_judge(messages: list[dict[str, str]], **kwargs: object) -> str:
        seen_judge_prompts.append(messages[1]["content"])
        seen_judge_kw.append(kwargs)
        return long_bad

    big_docs = [
        af.DocRef(
            id=f"ADR-{i}",
            title=f"T{i}",
            kind="adr",
            status="Accepted",
            path=Path("p"),
            body="z" * 2000,
        )
        for i in range(8)
    ]
    v_bad = asyncio.run(af.judge_architecture_fit("c", "a", "b", big_docs, _bad_judge))
    assert v_bad.rationale == f"unparseable: {'x' * 200}"
    assert seen_judge_kw[-1] == {"max_tokens": 2500}
    assert "ADR-5" in seen_judge_prompts[-1] and "ADR-6" not in seen_judge_prompts[-1]
    assert ("z" * 1500) in seen_judge_prompts[-1] and ("z" * 1501) not in seen_judge_prompts[-1]

    async def _no_conf_judge(messages: list[dict[str, str]], **kwargs: object) -> str:
        return '{"winner": "B", "rationale": "r"}'

    v_missing = asyncio.run(af.judge_architecture_fit("c", "a", "b", [], _no_conf_judge))
    assert v_missing.confidence == 0.0

    async def _null_conf_judge(messages: list[dict[str, str]], **kwargs: object) -> str:
        return '{"winner": "B", "rationale": "r", "confidence": null}'

    v_null = asyncio.run(af.judge_architecture_fit("c", "a", "b", [], _null_conf_judge))
    assert v_null.confidence == 0.0
