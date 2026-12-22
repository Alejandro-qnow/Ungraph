"""Unit: contrato DataObjectDocument + re-chunker (page/section/block/window)."""

from __future__ import annotations

from ungraph.domain.entities.data_object_document import (
    Block,
    BlockKind,
    DataObjectDocument,
    Extractor,
    Page,
    Source,
)
from ungraph.utils.data_object_rechunker import rechunk


def _doc() -> DataObjectDocument:
    blocks = [
        Block(
            "h1",
            BlockKind.HEADING,
            "1 Intro",
            page=1,
            order=0,
            section_path=["1 Intro"],
            level=1,
        ),
        Block(
            "p1",
            BlockKind.PARAGRAPH,
            "alpha " * 40,
            page=1,
            order=1,
            section_path=["1 Intro"],
        ),
        Block(
            "p2",
            BlockKind.PARAGRAPH,
            "beta " * 40,
            page=1,
            order=2,
            section_path=["1 Intro"],
        ),
        Block(
            "h2",
            BlockKind.HEADING,
            "2 Methods",
            page=2,
            order=3,
            section_path=["2 Methods"],
            level=1,
        ),
        Block(
            "p3",
            BlockKind.PARAGRAPH,
            "gamma " * 40,
            page=2,
            order=4,
            section_path=["2 Methods"],
        ),
        Block(
            "r1",
            BlockKind.REFERENCE,
            "[1] Noise ref.",
            page=3,
            order=5,
            section_path=["References"],
        ),
    ]
    return DataObjectDocument(
        doc_id="d1",
        source=Source(uri="x.pdf", media_type="pdf"),
        extractor=Extractor(name="test"),
        n_pages=3,
        pages=[Page(1), Page(2), Page(3)],
        blocks=blocks,
    ).recompute_offsets()


def test_offsets_anchor_canonical_text():
    d = _doc()
    txt = d.canonical_text()
    assert all(txt[b.char_start : b.char_end] == b.text for b in d.ordered_blocks())


def test_reference_excluded_by_default():
    chunks = rechunk(_doc(), strategy="block")
    assert all("Noise ref" not in c.text for c in chunks)
    assert len(chunks) == 5  # 6 bloques - 1 reference


def test_page_strategy_groups_by_page():
    chunks = rechunk(_doc(), strategy="page")
    pages = sorted({c.page_start for c in chunks})
    assert pages == [1, 2]  # page 3 era solo reference (excluida)
    assert all(c.page_start == c.page_end for c in chunks)


def test_section_strategy_groups_by_section():
    chunks = rechunk(_doc(), strategy="section")
    secs = ["/".join(c.section_path) for c in chunks]
    assert secs == ["1 Intro", "2 Methods"]


def test_window_respects_size_and_covers():
    chunks = rechunk(_doc(), strategy="window", chunk_size=300, chunk_overlap=50)
    assert len(chunks) >= 2
    assert all(c.doc_id == "d1" and c.strategy == "window" for c in chunks)
    # cubre contenido de ambas secciones
    joined = " ".join(c.text for c in chunks)
    assert "alpha" in joined and "gamma" in joined
