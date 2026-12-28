"""Unit: la carga de TXT y HTML no pierde ni corrompe contenido sin avisar."""

from __future__ import annotations

import pytest

from ungraph.infrastructure.services.html_cir_extractor import extract_web_document
from ungraph.infrastructure.services.langchain_document_loader_service import (
    LangChainDocumentLoaderService,
)
from ungraph.utils.handlers import detect_encoding

pytestmark = pytest.mark.unit

SPANISH = "El pingüino comió piñas en la montaña.\n"


def _outline(html: str | bytes) -> str:
    raw = html if isinstance(html, bytes) else html.encode("utf-8")
    return extract_web_document(raw, source_id="t").to_markdown_outline()


@pytest.mark.parametrize(
    "data",
    [
        ("plain ascii line.\n" * 2000 + SPANISH).encode("utf-8"),
        ("plain ascii line.\n" * 2000 + SPANISH).encode("cp1252"),
        SPANISH.encode("utf-8"),
        SPANISH.encode("utf-8-sig"),
        SPANISH.encode("utf-16"),
        ("x" * 9999 + SPANISH).encode("utf-8"),
    ],
    ids=["utf8-tarde", "cp1252-tarde", "utf8", "bom", "utf16", "corte-de-muestra"],
)
def test_txt_keeps_accents_wherever_they_appear(tmp_path, data):
    path = tmp_path / "doc.txt"
    path.write_bytes(data)
    text = LangChainDocumentLoaderService().load(path, clean=False)[0].content
    assert SPANISH.strip() in text
    assert not text.startswith("\ufeff")


def test_ascii_file_is_read_as_utf8(tmp_path):
    path = tmp_path / "doc.txt"
    path.write_bytes(b"plain")
    assert detect_encoding(path) == "utf-8"


@pytest.mark.parametrize(
    "fragment",
    [
        "<div>objetivo</div>",
        "<div><span>objetivo</span></div>",
        "<blockquote>objetivo</blockquote>",
        "<dl><dt>t</dt><dd>objetivo</dd></dl>",
        "<table><tr><td>objetivo</td></tr></table>",
        "<table><tr><td><p>objetivo</p></td></tr></table>",
        "<table><caption>objetivo</caption><tr><td>x</td></tr></table>",
        "<figure><figcaption>objetivo</figcaption></figure>",
        "<a href='#'><div>objetivo</div></a>",
        "<div><p>antes</p>objetivo<p>después</p></div>",
        "<p>antes<script>x()</script> objetivo</p>",
        "<div><!-- nota -->objetivo</div>",
        "<ul><li>padre<ul><li>objetivo</li></ul></li></ul>",
        "<article>uno</article><article>objetivo</article>",
    ],
)
def test_html_text_is_kept_exactly_once(fragment):
    outline = _outline(f"<html><body><h1>T</h1>{fragment}</body></html>")
    assert outline.count("objetivo") == 1


def test_html_table_keeps_rows_and_cells():
    outline = _outline(
        "<table><tr><th>País</th><th>Capital</th></tr>"
        "<tr><td>Colombia</td><td>Bogotá</td></tr></table>"
    )
    assert "País | Capital\nColombia | Bogotá" in outline


def test_html_line_break_separates_words():
    assert "unodos" not in _outline("<p>uno<br>dos</p>")


def test_html_skips_scripts_and_controls():
    outline = _outline(
        "<div>texto<script>malo()</script><button>Copiar</button></div>"
        "<nav><a href='/'>Inicio</a></nav>"
    )
    assert outline == "texto"


def test_html_respects_declared_encoding():
    page = '<html><head><meta charset="windows-1252"></head><body><p>niño</p></body></html>'
    assert _outline(page.encode("cp1252")) == "niño"
    assert _outline("<p>niño</p>".encode("cp1252")) == "niño"


def test_markdown_header_chunks_keep_their_headings():
    from ungraph.domain.entities.document import Document
    from ungraph.infrastructure.services.langchain_chunking_service import (
        LangChainChunkingService,
    )

    doc = Document.create(
        content="# Guía\n\nIntro.\n\n## Instalación\n\nPasos.",
        filename="a.html",
        file_type="html",
    )
    chunks, _ = LangChainChunkingService().smart_chunk(
        doc, preferred_strategy="markdown_header", evaluate_all=False
    )
    text = "\n".join(c.page_content for c in chunks)
    assert "Guía" in text and "Instalación" in text
