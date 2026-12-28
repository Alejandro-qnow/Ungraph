"""Unit: ingesta de PDF (disponibilidad del lector, páginas y contenido completo). Sin Neo4j."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ungraph.application.use_cases.ingest_document import IngestDocumentUseCase
from ungraph.infrastructure.services import langchain_document_loader_service as mod
from ungraph.infrastructure.services.langchain_chunking_service import (
    LangChainChunkingService,
)

PDF_READER_INSTALLED = mod.DOCLING_AVAILABLE


def make_pdf(pages: list[str]) -> bytes:
    """Un PDF mínimo con una línea de texto por página."""
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids [{kids}] >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 14 Tf 72 700 Td ({text}) Tj ET"
        objs.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>"
        )
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    )
    return out.encode("latin-1")


def _loader(
    monkeypatch, pages: dict[int, str], embedded=None, errors=()
) -> mod.LangChainDocumentLoaderService:
    """El cargador con un Docling simulado que devuelve estas páginas."""
    parsed = SimpleNamespace(
        pages=dict.fromkeys(pages),
        export_to_markdown=lambda page_no, image_placeholder: pages[page_no],
    )
    monkeypatch.setattr(mod, "DOCLING_AVAILABLE", True)
    loader = mod.LangChainDocumentLoaderService()
    loader._docling_converter = MagicMock()
    loader._docling_converter.convert.return_value = SimpleNamespace(
        document=parsed, errors=list(errors)
    )
    texts = embedded if embedded is not None else [""] * len(pages)
    monkeypatch.setattr(loader, "_pdf_embedded_text", lambda path: texts)
    return loader


def _ingest(loader, path: Path, **kwargs):
    embeddings = MagicMock()
    embeddings.generate_embeddings_batch.side_effect = lambda chunks: [
        MagicMock(vector=[0.0]) for _ in chunks
    ]
    use_case = IngestDocumentUseCase(
        document_loader_service=loader,
        chunking_service=LangChainChunkingService(),
        embedding_service=embeddings,
        index_service=MagicMock(),
        chunk_repository=MagicMock(),
    )
    return use_case.execute(path, persist_catalog_snapshot=False, **kwargs)


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    path = tmp_path / "paper.pdf"
    path.write_bytes(make_pdf(["Primera", "Segunda"]))
    return path


def test_without_the_reader_pdf_is_not_supported_and_the_error_says_what_to_install(
    monkeypatch, pdf
):
    monkeypatch.setattr(mod, "DOCLING_AVAILABLE", False)
    loader = mod.LangChainDocumentLoaderService()
    assert not loader.supports(pdf)
    with pytest.raises(ImportError, match=r"pip install 'ungraph\[pdf\]'"):
        loader.load(pdf)


def test_every_page_is_ingested_with_its_page_number(monkeypatch, pdf):
    """Antes solo entraba el primer documento: el resto del PDF se perdía sin avisar."""
    pages = {1: "Portada", 2: "  ", 3: "Fricción " * 60, 4: "Conclusiones"}
    chunks = _ingest(_loader(monkeypatch, pages), pdf, chunk_size=200, chunk_overlap=0)
    by_page: dict[int, str] = {}
    for ch in chunks:
        page = ch.metadata["page_number"]
        by_page[page] = by_page.get(page, "") + ch.page_content
    assert sorted(by_page) == [1, 3, 4]  # la vacía no entra ni corre la numeración
    assert by_page[3].count("Fricción") == 60
    assert [c.chunk_id_consecutive for c in chunks] == list(range(1, len(chunks) + 1))
    assert len(chunks) > 3


def test_an_explicit_chunking_strategy_also_reaches_every_page(monkeypatch, pdf):
    chunks = _ingest(
        _loader(monkeypatch, {1: "# A\n\nuno", 2: "# B\n\ndos"}),
        pdf,
        chunking_strategy="markdown_header",
    )
    assert {c.metadata["page_number"] for c in chunks} == {1, 2}


def test_a_page_docling_leaves_blank_uses_the_text_in_the_pdf_and_warns(
    monkeypatch, pdf, caplog
):
    """El OCR de Docling puede fallar en una página sin detener la conversión."""
    loader = _loader(
        monkeypatch, {1: "# Uno"}, embedded=["Uno", "Dos"], errors=["ocr roto"]
    )
    docs = loader.load(pdf)
    assert [(d.metadata["page_number"], d.content) for d in docs] == [
        (1, "# Uno"),
        (2, "Dos"),
    ]
    assert "[2]" in caplog.text and "ocr roto" in caplog.text


def test_a_pdf_without_text_says_so(monkeypatch, pdf):
    with pytest.raises(ValueError, match="no tiene texto.*ocr roto"):
        _loader(monkeypatch, {1: "", 2: " "}, errors=["ocr roto"]).load(pdf)


@pytest.mark.skipif(not PDF_READER_INSTALLED, reason="pide el extra ungraph[pdf]")
@pytest.mark.integration
def test_a_real_two_page_pdf_enters_whole(pdf):
    """Con Docling de verdad (descarga sus modelos la primera vez)."""
    pdf.write_bytes(
        make_pdf(["Friction hysteresis dissipates energy", "Hydrogel crawlers move"])
    )
    chunks = _ingest(mod.LangChainDocumentLoaderService(), pdf)
    text = {c.metadata["page_number"]: c.page_content for c in chunks}
    assert "hysteresis" in text[1] and "crawlers" in text[2]
