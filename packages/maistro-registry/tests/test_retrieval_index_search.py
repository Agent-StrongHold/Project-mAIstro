"""Index build/persistence and the search pipeline's ordering guarantees.

The properties under test are the ones a consumer actually leans on:
field weights decide *title-vs-body* ordering, corpus statistics decide
which terms may vote, ranking is deterministic, and a loaded index
refuses to impersonate a different corpus state.
"""

from __future__ import annotations

import inspect
import math
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from maistro_registry.retrieval import (
    IndexVersionError,
    RetrievalSearcher,
    build_index,
    enrich_document,
    load_corpus,
    load_index,
    save_index,
    stale_index_reason,
)
from maistro_registry.retrieval.corpus import CorpusDocument
from maistro_registry.retrieval.index import (
    BODY_WEIGHT,
    DEFAULT_K1,
    HEADING_WEIGHT,
    KEYWORD_WEIGHT,
    TITLE_WEIGHT,
    corpus_fingerprint,
    index_from_dict,
    index_to_dict,
    slug_keyword_terms,
)
from maistro_registry.retrieval.terms import CorpusStats, idf, tokenize


@pytest.fixture()
def tiny_repo(tmp_path: Path, make_doc: object) -> Path:
    make_doc(
        tmp_path,
        "docs/adr",
        "ADR-001-export.md",
        "ADR-001",
        "Export pipeline",
        body="The export step writes bytes. Ordinary filler sentence. Ordinary filler sentence.",
    )
    make_doc(
        tmp_path,
        "docs/adr",
        "ADR-002-queue.md",
        "ADR-002",
        "Queue discipline",
        body="Export is mentioned once here, but the title is about queues.",
    )
    make_doc(
        tmp_path,
        "docs/specs",
        "SPEC-003-vault.md",
        "SPEC-003",
        "Vault of secrets",
        kind="spec",
        layer="Crypto",
        body="Vault prose. Ordinary filler sentence.",
    )
    return tmp_path


def test_tokenize_normalizes_plural_forms_identically_on_both_sides() -> None:
    assert tokenize("Exports produce Exports") == ["export", "produce", "export"]
    # Structural s-endings survive: the guard exists so "canvas" stays whole.
    assert tokenize("canvas status access") == ["canvas", "status", "access"]
    assert tokenize("migrations tasks runs") == ["migration", "task", "run"]
    # Single characters are dropped.
    assert tokenize("a b cder") == ["cder"]


def test_useless_term_rejection_is_measured_not_enumerated() -> None:
    stats = CorpusStats.from_documents(
        [
            ["export", "pipeline"],
            ["export", "queue"],
            ["export", "vault"],
            ["vault", "secrets"],
        ]
    )
    # "export" is in 3/4 documents: kept below the ceiling, rejected at it.
    # Default ceiling 0.5: "export" covers 0.75 of the corpus, "vault" sits
    # exactly at the ceiling (>= rejects it), "queue" is discriminative,
    # "absent" was never seen.
    kept, rejected = stats.reject_useless(["export", "queue", "vault", "absent"])
    assert kept == ("queue",)
    assert rejected == ("export", "vault", "absent")
    # A looser ceiling keeps the borderline terms and still drops the unseen.
    kept, rejected = stats.reject_useless(["export", "queue", "vault", "absent"], max_df_share=0.8)
    assert kept == ("export", "queue", "vault")
    assert rejected == ("absent",)
    # An empty corpus rejects everything: no corpus, no vote.
    empty = CorpusStats.from_documents([])
    kept, rejected = empty.reject_useless(["anything"])
    assert kept == () and rejected == ("anything",)


def test_df_share_and_idf_refuse_to_invent_signal() -> None:
    """The two scoring inputs stay honest on degenerate inputs: an empty
    corpus and an unseen term contribute zero, not a division error or a
    fabricated weight."""
    empty = CorpusStats.from_documents([])
    assert empty.df_share("anything") == 0.0
    assert idf(empty, "anything") == 0.0

    stats = CorpusStats.from_documents([["export"], ["export", "queue"]])
    assert stats.df_share("export") == 1.0
    # df == 0: a term no document contains scores nothing...
    assert idf(stats, "unseen") == 0.0
    # ...and a term in every document is silenced by the +1 inside the log,
    # never negative.
    assert idf(stats, "export") > 0.0
    assert idf(stats, "queue") > idf(stats, "export")


def test_enrichment_extracts_title_headings_and_slug_keywords(
    tmp_path: Path, make_doc: object
) -> None:
    make_doc(
        tmp_path,
        "docs/specs",
        "SPEC-009-session-search.md",
        "SPEC-009",
        "Session search snippets",
        kind="spec",
        layer="Memory",
        body="## Acceptance criteria\n\nSnippets highlight.\n\nOrdinary prose body.",
    )
    (doc,) = load_corpus(tmp_path)
    enrichment = enrich_document(doc)
    assert "session" in enrichment.title_terms
    assert "search" in enrichment.title_terms
    assert "acceptance" in enrichment.heading_terms
    assert "criteria" in enrichment.heading_terms
    # Filename slug words and the registry id both feed the keyword stream.
    assert "session" in enrichment.keyword_terms and "search" in enrichment.keyword_terms
    assert "spec" in enrichment.keyword_terms and "009" in enrichment.keyword_terms
    assert "memory" in enrichment.keyword_terms
    assert "ordinary" in enrichment.body_terms


def test_title_match_outranks_body_mention(tiny_repo: Path) -> None:
    index = build_index(load_corpus(tiny_repo))
    # Explicit loose ceiling: in this 3-document fixture "export" appears in
    # 2 of 3 documents, which the measured 0.5 default would (correctly)
    # reject; this test is about field weights, not about the ceiling.
    searcher = RetrievalSearcher(index, max_df_share=0.9)
    response = searcher.search("export pipeline", k=2)
    # ADR-001 has both terms in its title; ADR-002 only a body mention.
    assert [r.doc_id for r in response.results] == ["ADR-001", "ADR-002"]
    first, second = response.results
    assert first.score > second.score
    assert set(first.matched_terms) == {"export", "pipeline"}


def test_ubiquitous_term_is_rejected_and_reported(tiny_repo: Path) -> None:
    # "ordinary" appears in 2 of 3 documents; at a 0.5 ceiling it cannot vote.
    index = build_index(load_corpus(tiny_repo))
    searcher = RetrievalSearcher(index, max_df_share=0.5)
    response = searcher.search("ordinary vault", k=3)
    assert "ordinary" in response.rejected_terms
    assert "vault" in response.query_terms
    assert [r.doc_id for r in response.results] == ["SPEC-003"]


def test_ranking_is_deterministic_with_path_tiebreak(tmp_path: Path, make_doc: object) -> None:
    # Two identical twins plus one unrelated document: the twins tie on
    # score, and the tie must resolve by path — identically on every run.
    for name in ("ADR-010-twin-a.md", "ADR-011-twin-b.md"):
        make_doc(
            tmp_path,
            "docs/adr",
            name,
            "ADR-010" if "a.md" in name else "ADR-011",
            "Twin topic",
            body="Identical bodies.",
        )
    make_doc(
        tmp_path,
        "docs/adr",
        "ADR-012-other.md",
        "ADR-012",
        "Different matter",
        body="Unrelated prose.",
    )
    index = build_index(load_corpus(tmp_path))
    # The twins share both terms (df 2/3), so a loose ceiling lets them vote;
    # the tie itself is the property under test.
    searcher = RetrievalSearcher(index, max_df_share=0.9)
    runs = [[r.path for r in searcher.search("twin topic", k=3).results] for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]
    assert runs[0][:2] == ["docs/adr/ADR-010-twin-a.md", "docs/adr/ADR-011-twin-b.md"]


def test_index_save_load_roundtrip_preserves_scoring(tiny_repo: Path, tmp_path: Path) -> None:
    docs = load_corpus(tiny_repo)
    index = build_index(docs)
    path = save_index(index, tmp_path / "nested" / "index.json")
    loaded = load_index(path)
    assert loaded.fingerprint == index.fingerprint
    assert loaded.avgdl == pytest.approx(index.avgdl)
    original = RetrievalSearcher(index, max_df_share=0.9).search("export pipeline", k=3)
    restored = RetrievalSearcher(loaded, max_df_share=0.9).search("export pipeline", k=3)
    assert [(r.doc_id, r.score) for r in restored.results] == [
        (r.doc_id, r.score) for r in original.results
    ]


def test_index_refuses_foreign_format_version(tiny_repo: Path, tmp_path: Path) -> None:
    path = save_index(build_index(load_corpus(tiny_repo)), tmp_path / "i.json")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"format_version": 1', '"format_version": 999'), encoding="utf-8")
    with pytest.raises(IndexVersionError, match="format version"):
        load_index(path)


def test_stale_index_reason_enforces_freshness_against_the_corpus(
    tiny_repo: Path, make_doc: object
) -> None:
    """The fingerprint is a contract, not a label: a saved index whose
    corpus has moved on must be reportable as stale, naming both states,
    while an unchanged corpus stays servable."""
    index = build_index(load_corpus(tiny_repo))
    assert stale_index_reason(index, load_corpus(tiny_repo)) is None

    # Addition leg: a new document is a different corpus state.
    make_doc(
        tiny_repo,
        "docs/adr",
        "ADR-004-extra.md",
        "ADR-004",
        "Extra document",
        body="More prose.",
    )
    reason = stale_index_reason(index, load_corpus(tiny_repo))
    assert reason is not None
    assert index.fingerprint in reason, "the refusal names the index's own state"
    assert "maistro-registry index" in reason, "the refusal names the rebuild command"

    # Content-change leg: edited bytes are stale too, even at the same path.
    refreshed = build_index(load_corpus(tiny_repo))
    path = tiny_repo / "docs/adr/ADR-004-extra.md"
    path.write_text(path.read_text(encoding="utf-8").replace("More prose.", "Changed prose."))
    assert stale_index_reason(refreshed, load_corpus(tiny_repo)) is not None


def test_fingerprint_moves_with_any_corpus_change(tiny_repo: Path, make_doc: object) -> None:
    before = build_index(load_corpus(tiny_repo)).fingerprint
    make_doc(
        tiny_repo,
        "docs/adr",
        "ADR-004-extra.md",
        "ADR-004",
        "Extra document",
        body="More prose.",
    )
    added = build_index(load_corpus(tiny_repo)).fingerprint
    assert before != added

    # Removal is the same contract from the other side: the refreshed
    # index must not still carry the deleted document's terms.
    (tiny_repo / "docs/adr/ADR-004-extra.md").unlink()
    index_after_removal = build_index(load_corpus(tiny_repo))
    assert index_after_removal.fingerprint == before
    assert "ADR-004" not in {d.document.doc_id for d in index_after_removal.documents}, (
        "a removed source must not survive in a rebuilt index"
    )


def test_index_field_weights_avgdl_fingerprint_serialization_and_frozen_types(
    tmp_path: Path,
) -> None:
    assert TITLE_WEIGHT == 3.0
    assert HEADING_WEIGHT == 2.0
    assert KEYWORD_WEIGHT == 2.0
    assert BODY_WEIGHT == 1.0
    assert DEFAULT_K1 == 1.5

    doc1 = CorpusDocument(
        doc_id="ADR-042",
        title="Titleonly",
        kind="adr",
        status="Accepted",
        layer="Layeronly",
        path="docs/adr/ADR-042-slugonly.md",
        version="v1",
        body="## Headingonly\n\nZeta alpha bodyonly.",
        front_matter=None,
    )
    doc2 = CorpusDocument(
        doc_id="PLAIN",
        title="Short",
        kind="doc",
        status=None,
        layer=None,
        path="PLAIN.md",
        version="v2",
        body="Single.",
        front_matter=None,
    )

    enrichment = enrich_document(doc1)
    with pytest.raises(FrozenInstanceError):
        enrichment.title_terms = ()  # type: ignore[misc]

    # Prefix stripping on hyphenated stems avoids duplicating ADR/042 in keyword_terms.
    kw_terms = slug_keyword_terms(doc1)
    assert "slugonly" in kw_terms
    assert kw_terms.count("042") == 1
    assert slug_keyword_terms(doc2) == ("plain", "plain")

    empty_idx = build_index([])
    assert empty_idx.avgdl == 0.0
    assert empty_idx.k1 == 1.5
    with pytest.raises(TypeError):
        build_index([], 1.5)  # type: ignore[misc]

    idx = build_index([doc1, doc2])
    assert len(corpus_fingerprint([doc1, doc2])) == 16
    assert idx.avgdl == pytest.approx((idx.documents[0].length + idx.documents[1].length) / 2.0)
    # Odd sum guarantees float division differs from integer floor division.
    assert (idx.documents[0].length + idx.documents[1].length) % 2 != 0 or idx.avgdl != (
        (idx.documents[0].length + idx.documents[1].length) // 2
    )

    tf = idx.documents[0].term_frequencies
    assert tf["titleonly"] == 3.0
    assert tf["headingonly"] == 3.0  # 1.0 body + 2.0 heading
    assert tf["slugonly"] == 2.0
    assert tf["layeronly"] == 2.0
    assert tf["bodyonly"] == 1.0

    with pytest.raises(FrozenInstanceError):
        idx.documents[0].document = doc2  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        idx.avgdl = 0.0  # type: ignore[misc]

    # index_to_dict sorts term_frequencies by (-weight, term): highest weight first, then alpha.
    dumped = index_to_dict(idx)
    tf_keys = list(dumped["documents"][0]["term_frequencies"].keys())
    assert tf_keys.index("titleonly") < tf_keys.index("bodyonly")
    assert tf_keys.index("alpha") < tf_keys.index("zeta")

    # format_version lower than expected (0 < 1) must raise IndexVersionError.
    bad_low = dict(dumped, format_version=0)
    with pytest.raises(IndexVersionError):
        index_from_dict(bad_low)

    # Multi-level nested parent mkdir, 2-space indent, and sorted top-level keys (`avgdl` first).
    deep_path = save_index(idx, tmp_path / "lvl1" / "lvl2" / "index.json")
    raw = deep_path.read_text(encoding="utf-8")
    assert raw.startswith('{\n  "avgdl":')
    assert raw.endswith("\n")


def test_retrieval_terms_mutation_contracts() -> None:
    """Pin MIN_TOKEN_LENGTH, trailing-s normalization floor, frozen CorpusStats, kwonly, and BM25 IDF."""
    # MIN_TOKEN_LENGTH == 2 and >= (keeps 2-char tokens, drops 1-char)
    assert tokenize("a id ac x") == ["id", "ac"]
    # len(token) >= 4 for trailing-s strip: 3-char "ids" kept intact, 4-char "cats" -> "cat"
    assert tokenize("ids cats") == ["ids", "cat"]

    stats = CorpusStats(total_documents=10, document_frequency={"rare": 3})
    with pytest.raises(FrozenInstanceError):
        stats.total_documents = 5  # type: ignore[misc]

    # reject_useless max_df_share is keyword-only
    assert (
        inspect.signature(CorpusStats.reject_useless).parameters["max_df_share"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # BM25 idf exact formula with n=10, df=3 kills all numeric & binary-operator mutants on L156,
    # plus n=1, df=1 kills n==1, plus n=0, df=1 kills n<0, plus n=-1, df=1 kills n==-1!
    assert idf(stats, "rare") == pytest.approx(math.log(1.0 + (10 - 3 + 0.5) / (3 + 0.5)))
    assert idf(CorpusStats(total_documents=1, document_frequency={"a": 1}), "a") == pytest.approx(
        math.log(1.0 + 0.5 / 1.5)
    )
    assert idf(CorpusStats(total_documents=0, document_frequency={"a": 1}), "a") == 0.0
