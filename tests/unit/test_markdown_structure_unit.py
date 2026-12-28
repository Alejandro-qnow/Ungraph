"""Unit: Markdown se guarda como Markdown, desde la carga hasta los chunks."""

from __future__ import annotations

import pytest

from ungraph.infrastructure.services.html_cir_extractor import extract_web_document
from ungraph.infrastructure.services.langchain_chunking_service import (
    LangChainChunkingService,
)
from ungraph.infrastructure.services.langchain_document_loader_service import (
    LangChainDocumentLoaderService,
)
from ungraph.infrastructure.services.simple_text_cleaning_service import (
    SimpleTextCleaningService,
)
from ungraph.utils.markdown_text import split_markdown_sections

pytestmark = pytest.mark.unit

DOC = """# Guía

Texto   con [enlace](https://ejemplo.com/a) y `código`.

## Tabla

| País | Capital |
|---|---|
| Colombia | Bogotá |

- uno
  - anidado

```python
# no es un encabezado
def f(x):
    if x:
        return  x + 1


    return 0
```

### Fin

Último párrafo.
"""


def _load(tmp_path, text: str, name: str = "doc.md", clean: bool = True):
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    loader = LangChainDocumentLoaderService(
        text_cleaning_service=SimpleTextCleaningService()
    )
    return loader.load(path, clean=clean)


def test_loader_keeps_markdown_and_only_cleans_prose(tmp_path):
    (doc,) = _load(tmp_path, DOC)
    assert doc.file_type == "markdown"
    assert doc.content == DOC.replace("Texto   con", "Texto con").strip()


def test_loader_without_cleaning_returns_the_file(tmp_path):
    assert _load(tmp_path, DOC, clean=False)[0].content == DOC


@pytest.mark.parametrize("strategy", ["markdown_header", "recursive"])
def test_chunks_keep_structure(tmp_path, strategy):
    (doc,) = _load(tmp_path, DOC)
    chunks, _ = LangChainChunkingService().smart_chunk(
        doc, preferred_strategy=strategy, evaluate_all=False, chunk_size=1000
    )
    text = "\n".join(c.page_content for c in chunks)
    for piece in (
        "# Guía",
        "## Tabla",
        "### Fin",
        "| Colombia | Bogotá |",
        "  - anidado",
        "    if x:\n        return  x + 1",
        "(https://ejemplo.com/a)",
    ):
        assert piece in text


def test_sections_ignore_headings_inside_code():
    sections = split_markdown_sections(DOC)
    assert [m for _, m in sections] == [
        {"Header 1": "Guía"},
        {"Header 1": "Guía", "Header 2": "Tabla"},
        {"Header 1": "Guía", "Header 2": "Tabla", "Header 3": "Fin"},
    ]
    assert "\n".join(t for t, _ in sections) == DOC.rstrip("\n")


def test_sections_reset_lower_levels_and_keep_the_preamble():
    sections = split_markdown_sections("intro\n# A\n### x\n# B ##\nfin")
    assert sections == [
        ("intro", {}),
        ("# A", {"Header 1": "A"}),
        ("### x", {"Header 1": "A", "Header 3": "x"}),
        ("# B ##\nfin", {"Header 1": "B"}),
    ]


def test_embedded_images_do_not_flood_the_text(tmp_path):
    text = f"antes\n\n![logo](data:image/png;base64,{'A' * 5000})\n\ndespués"
    content = _load(tmp_path, text)[0].content
    assert "![logo](" in content and "después" in content
    assert len(content) < 100


def test_tilde_fence_and_longer_fence_are_code(tmp_path):
    text = "~~~\na   b\n```\n  c\n~~~\n\n````\n```\nd   e\n````\n\nf   g"
    assert _load(tmp_path, text)[0].content == text.replace("f   g", "f g")


def test_html_code_keeps_indentation(tmp_path):
    html = "<h1>T</h1><pre>def f():\n    return  1</pre>"
    content = _load(tmp_path, html, name="a.html")[0].content
    assert "```\ndef f():\n    return  1\n```" in content


def test_html_code_with_backticks_does_not_close_the_fence():
    outline = extract_web_document(
        "<pre>```\nx\n```</pre><p>fin</p>".encode(), source_id="t"
    ).to_markdown_outline()
    assert outline == "````\n```\nx\n```\n````\n\nfin"
