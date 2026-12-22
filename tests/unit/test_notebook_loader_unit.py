"""Unit: soporte de notebooks .ipynb (carga, tipo, huellas, ingesta por celda). Sin Neo4j."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ungraph.application.use_cases.ingest_document import IngestDocumentUseCase
from ungraph.domain.value_objects.document_type import DocumentType
from ungraph.domain.value_objects.notebook import (
    notebook_fingerprints,
    source_identity_sha256,
)
from ungraph.infrastructure.services.langchain_chunking_service import (
    LangChainChunkingService,
)
from ungraph.infrastructure.services.langchain_document_loader_service import (
    LangChainDocumentLoaderService,
)

PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
CODE = "def f(x):\n    if x:\n        return 1\n    return 2\n\nprint(f(1))"


def _nb() -> dict:
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"name": "python3", "language": "python"}},
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": ["# Titulo\n", "Intro"],
            },
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": 1,
                "source": CODE,
                "outputs": [
                    {"output_type": "stream", "name": "stdout", "text": ["1\n"]}
                ],
            },
            {"cell_type": "markdown", "metadata": {}, "source": "## Grafica"},
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": 2,
                "source": "plot()",
                "outputs": [
                    {
                        "output_type": "display_data",
                        "metadata": {},
                        "data": {"image/png": PNG_B64, "text/plain": ["<Figure>"]},
                    }
                ],
            },
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": 3,
                "source": "1/0",
                "outputs": [
                    {
                        "output_type": "error",
                        "ename": "ZeroDivisionError",
                        "evalue": "division by zero",
                        "traceback": ["\x1b[0;31mtb"],
                    }
                ],
            },
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": None,
                "source": "  \n",
                "outputs": [],
            },
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": 4,
                "source": "big()",
                "outputs": [
                    {"output_type": "stream", "name": "stdout", "text": "x" * 5000}
                ],
            },
        ],
    }


def _write(tmp_path: Path, nb: dict, name: str = "n.ipynb") -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(nb), encoding="utf-8")
    return p


def test_supports_and_document_type():
    loader = LangChainDocumentLoaderService()
    assert loader.supports(Path("a.ipynb")) and loader.supports(Path("A.IPYNB"))
    assert DocumentType.from_filename("x.ipynb") == DocumentType.NOTEBOOK
    assert DocumentType.NOTEBOOK.value == "notebook"


def test_pages_order_and_metadata(tmp_path):
    docs = LangChainDocumentLoaderService().load(_write(tmp_path, _nb()))
    assert [d.metadata["cell_index"] for d in docs] == [
        0,
        1,
        2,
        3,
        4,
        6,
    ]  # la 5 (vacía) se omite
    assert all(d.file_type == "notebook" for d in docs)
    m = [d.metadata for d in docs]
    assert (
        m[0]["cell_type"] == "markdown"
        and m[0]["section"] == "Titulo"
        and m[0]["section_level"] == 1
    )
    assert m[1]["cell_type"] == "code" and m[1]["execution_count"] == 1
    assert (
        m[1]["cell_language"] == "python"
        and m[1]["has_output"]
        and not m[1]["has_image_output"]
    )
    assert m[1]["section"] == "Titulo"
    assert m[2]["section"] == "Grafica" and m[2]["section_level"] == 2
    assert m[3]["has_image_output"] and m[3]["section"] == "Grafica"
    assert m[4]["has_error_output"]
    assert "ZeroDivisionError: division by zero" in docs[4].content
    assert "tb" not in docs[4].content  # el traceback no entra
    for v in m[0].values():
        assert isinstance(v, (str, int, bool, type(None)))


def test_code_indentation_stdout_and_image_excluded(tmp_path):
    docs = LangChainDocumentLoaderService().load(_write(tmp_path, _nb()))
    assert "    if x:\n        return 1" in docs[1].content
    assert docs[1].content.startswith("```python\n") and "Salida:\n1" in docs[1].content
    assert PNG_B64 not in docs[3].content and "<Figure>" in docs[3].content


def test_truncation_and_code_not_cleaned(tmp_path):
    cleaner = MagicMock()
    cleaner.clean.side_effect = lambda t: " ".join(t.split())
    loader = LangChainDocumentLoaderService(text_cleaning_service=cleaner)
    docs = loader.load(_write(tmp_path, _nb()), clean=True, max_output_chars=100)
    assert "    if x:" in docs[1].content  # código intacto
    assert "salida truncada: 4900" in docs[5].content
    assert docs[5].content.count("x") == 100
    assert all(c.args[0] != CODE for c in cleaner.clean.call_args_list)


def test_fingerprints_reexecution_vs_edit(tmp_path):
    base = _nb()
    fp0 = notebook_fingerprints(base)
    rerun = copy.deepcopy(base)
    rerun["cells"][1]["execution_count"] = 9
    rerun["cells"][1]["outputs"][0]["text"] = ["2\n"]
    fp1 = notebook_fingerprints(rerun)
    assert fp1["notebook_source_sha256"] == fp0["notebook_source_sha256"]
    assert fp1["notebook_outputs_sha256"] != fp0["notebook_outputs_sha256"]
    edited = copy.deepcopy(base)
    edited["cells"][1]["source"] = CODE + "\n# nota"
    fp2 = notebook_fingerprints(edited)
    assert fp2["notebook_source_sha256"] != fp0["notebook_source_sha256"]
    assert fp2["notebook_outputs_sha256"] == fp0["notebook_outputs_sha256"]
    # identidad de catálogo
    p0, p1 = _write(tmp_path, base, "a.ipynb"), _write(tmp_path, rerun, "b.ipynb")
    assert source_identity_sha256(p0) == source_identity_sha256(p1)
    assert source_identity_sha256(p0, "bytes") != source_identity_sha256(p1, "bytes")
    docs = LangChainDocumentLoaderService().load(p0)
    assert docs[0].metadata["notebook_source_sha256"] == fp0["notebook_source_sha256"]


def test_non_notebook_identity_is_bytes(tmp_path):
    import hashlib

    p = tmp_path / "a.md"
    p.write_text("# x", encoding="utf-8")
    assert source_identity_sha256(p) == hashlib.sha256(p.read_bytes()).hexdigest()


def test_v3_and_invalid_errors(tmp_path):
    loader = LangChainDocumentLoaderService()
    with pytest.raises(ValueError, match="v3"):
        loader.load(_write(tmp_path, {"nbformat": 3, "worksheets": []}))
    bad = tmp_path / "bad.ipynb"
    bad.write_text("no json", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        loader.load(bad)


def test_ingest_one_page_per_cell(tmp_path):
    path = _write(tmp_path, _nb())
    loader = LangChainDocumentLoaderService()
    repo = MagicMock()
    embedding = MagicMock()
    embedding.generate_embeddings_batch.side_effect = lambda chunks: [
        MagicMock(vector=[0.0], dimensions=1, encoder_info="t") for _ in chunks
    ]
    uc = IngestDocumentUseCase(
        document_loader_service=loader,
        chunking_service=LangChainChunkingService(),
        embedding_service=embedding,
        index_service=MagicMock(),
        chunk_repository=repo,
        inference_service=None,
    )
    chunks = uc.execute(path)
    assert [c.chunk_id_consecutive for c in chunks] == list(range(1, len(chunks) + 1))
    assert sorted({c.metadata["page_number"] for c in chunks}) == [1, 2, 3, 4, 5, 7]
    assert {c.metadata["cell_type"] for c in chunks} == {"markdown", "code"}


# --- Persistencia: propiedades de celda en Page/Chunk y de notebook en File (sin Neo4j) ---


def _repo_calls(chunk):
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )

    repo = Neo4jChunkRepository(database="db")
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    repo._driver = driver
    repo.save_batch([chunk])
    return session.execute_write.call_args


def _chunk(meta):
    from ungraph.domain.entities.chunk import Chunk

    return Chunk(
        id="c1",
        page_content="x",
        metadata={"filename": "n.ipynb", "page_number": 2, **meta},
        chunk_id_consecutive=1,
        embeddings=[0.1],
        embeddings_dimensions=1,
    )


def test_repository_passes_cell_and_file_properties():
    args, kw = _repo_calls(
        _chunk(
            {
                "cell_index": 1,
                "cell_type": "code",
                "execution_count": None,
                "cell_language": "python",
                "has_output": True,
                "has_image_output": False,
                "has_error_output": False,
                "section": "Titulo",
                "section_level": 1,
                "file_path": "/x",
                "cell_junk": 1,
                "notebook_source_sha256": "a",
                "notebook_outputs_sha256": "b",
                "notebook_cell_count": 7,
            }
        )
    )
    assert kw["chunk_properties"] == {
        "cell_index": 1,
        "cell_type": "code",
        "cell_language": "python",
        "has_output": True,
        "has_image_output": False,
        "has_error_output": False,
        "section": "Titulo",
        "section_level": 1,
    }  # execution_count None omitido; claves fuera de la lista blanca no viajan
    assert kw["file_properties"] == {
        "notebook_source_sha256": "a",
        "notebook_outputs_sha256": "b",
        "notebook_cell_count": 7,
    }


def test_repository_plain_chunk_unchanged():
    args, kw = _repo_calls(_chunk({"file_path": "/x.md"}))
    assert "chunk_properties" not in kw and "file_properties" not in kw


def test_cypher_for_notebook_and_plain():
    from ungraph.utils.graph_operations import extract_document_structure

    def run(**kw):
        tx = MagicMock()
        extract_document_structure(
            tx,
            filename="n.ipynb",
            page_number=2,
            chunk_id="c",
            page_content="x",
            is_unitary=False,
            embeddings=[0.1],
            embeddings_dimensions=1,
            embedding_encoder_info="t",
            chunk_id_consecutive=1,
            **kw,
        )
        return tx.run.call_args

    (q_plain,), kw_plain = run()
    assert "chunk_props" not in q_plain and "file_props" not in q_plain
    assert q_plain.rstrip().endswith("MERGE (p)-[:HAS_CHUNK]->(c)")
    (q,), kw = run(
        chunk_properties={"cell_type": "code"},
        file_properties={"notebook_cell_count": 3},
    )
    assert q.startswith(q_plain.rstrip())
    assert (
        "SET p += $chunk_props, c += $chunk_props" in q and "SET f += $file_props" in q
    )
    assert kw["chunk_props"] == {"cell_type": "code"} and kw["file_props"] == {
        "notebook_cell_count": 3
    }
