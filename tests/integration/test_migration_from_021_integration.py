"""Integration: un grafo creado con la 0.2.1 real se migra con los pasos de la guía.

Necesita Neo4j y ``UNGRAPH_LEGACY_PYTHON``: el Python de un entorno con ``ungraph==0.2.1``.
La fixture ``neo4j_clean_bundle`` vacía el grafo, así que no debe apuntar a una base con datos.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

import ungraph
from tests.migration.seed_legacy import FakeEncoder

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "guides" / "sp-migration-0.2.2.md"
OPTIONS = {"chunk_size": 500, "chunk_overlap": 0, "inference_mode": "none"}
LATE_ACCENTS = "plain ascii line.\n" * 700 + "La canción del niño."
HTML = (
    "<h1>Título</h1><p>Intro.</p><table><tr><td>celda_uno</td></tr></table>"
    "<h2>Sección</h2><div>texto_suelto</div><p>Fin.</p>"
)
FILES = {
    "single.txt": LATE_ACCENTS,
    "keep.txt": "Documento que nadie migra.",
    "page.html": HTML,
    "guide.md": "# Guía\n\n```python\nif a:\n    b\n```\n",
    # Contenido propio: la guardia sin saber compara el hash con todo el catálogo.
    "scoped.html": HTML + "<p>Otro.</p>",
}
MIGRATED = ["single.txt", "page.html", "guide.md"]


@pytest.fixture
def legacy_graph(neo4j_clean_bundle, tmp_path, monkeypatch):
    python = os.environ.get("UNGRAPH_LEGACY_PYTHON")
    if not python:
        pytest.skip("Define UNGRAPH_LEGACY_PYTHON (entorno con ungraph==0.2.1).")
    for name, text in FILES.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    done = subprocess.run(
        # -I: ignora PYTHONPATH y el directorio actual.
        [python, "-I", str(ROOT / "tests/migration/seed_legacy.py"), str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=280,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    assert "SEEDED 0.2.1" in done.stdout

    from ungraph.infrastructure.services import huggingface_embedding_service as hf

    monkeypatch.setattr(hf, "HuggingFaceEmbeddings", FakeEncoder)
    return neo4j_clean_bundle, tmp_path


def _run(bundle, query: str, **params):
    with bundle["driver"].session(database=bundle["database"]) as session:
        return [dict(r) for r in session.run(query, **params)]


def _texts(bundle, name: str) -> list[str]:
    rows = _run(
        bundle,
        "MATCH (:File {filename: $n})-[:CONTAINS]->(:Page)-[:HAS_CHUNK]->(c:Chunk) "
        "RETURN c.page_content AS t ORDER BY c.chunk_id_consecutive",
        n=name,
    )
    return [r["t"] for r in rows]


def _document_nodes(bundle, name: str):
    return _run(
        bundle,
        "MATCH (n) WHERE n.filename = $n OR n.canonical_filename = $n "
        "RETURN elementId(n) AS id, properties(n) AS p ORDER BY id",
        n=name,
    )


def _guide_statements() -> list[str]:
    (block,) = re.findall(
        r"```cypher\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.DOTALL
    )
    return [s.strip() for s in block.split(";") if s.strip()]


def test_reingesting_without_deleting_does_not_migrate(legacy_graph):
    """Lo que la guía advierte: por eso pide borrar antes."""
    bundle, folder = legacy_graph
    before = _texts(bundle, "single.txt")
    assert "canción" not in "\n".join(before)

    ungraph.ingest_document(folder / "single.txt", **OPTIONS)
    after = _texts(bundle, "single.txt")
    assert len(after) > len(before) and set(before) <= set(after)

    ((_, status, reason),) = ungraph.bulk_ingest_documents(
        [folder / "page.html"], **OPTIONS
    )
    assert (status, reason) == ("skipped", "catalog_sha256_match")


def test_guide_steps_replace_the_old_content(legacy_graph):
    bundle, folder = legacy_graph
    assert "celda_uno" not in "\n".join(_texts(bundle, "page.html"))
    untouched = {n: _document_nodes(bundle, n) for n in ("keep.txt", "scoped.html")}
    assert all(untouched.values())

    for statement in _guide_statements():
        _run(bundle, statement, filenames=MIGRATED)
    for name in MIGRATED:
        assert _document_nodes(bundle, name) == []
    for name, nodes in untouched.items():
        assert _document_nodes(bundle, name) == nodes

    ungraph.ingest_document(folder / "single.txt", **OPTIONS)
    outcomes = ungraph.bulk_ingest_documents(
        [folder / "page.html", folder / "guide.md"], **OPTIONS
    )
    assert [o[1] for o in outcomes] == ["ok", "ok"]

    txt = "\n".join(_texts(bundle, "single.txt"))
    assert "La canción del niño." in txt and "Ã" not in txt
    html = "\n".join(_texts(bundle, "page.html"))
    for piece in ("Título", "celda_uno", "Sección", "texto_suelto"):
        assert html.count(piece) == 1
    assert _texts(bundle, "guide.md") == [FILES["guide.md"].strip()]

    # Una sola cadena NEXT_CHUNK por documento, sin enlaces a fragmentos viejos.
    for name in MIGRATED:
        (row,) = _run(
            bundle,
            "MATCH (c:Chunk {filename: $n}) OPTIONAL MATCH (c)-[r:NEXT_CHUNK]->() "
            "RETURN count(DISTINCT c) AS chunks, count(r) AS links, "
            "count(DISTINCT c.source_document_uid) AS versions",
            n=name,
        )
        assert row["links"] == row["chunks"] - 1 and row["versions"] == 1
    assert ungraph.search("canción", limit=3)


def test_guide_steps_for_a_saber(legacy_graph):
    bundle, folder = legacy_graph
    others = {n: _document_nodes(bundle, n) for n in MIGRATED}
    ungraph.delete_saber("s1", documents=["scoped.html"])
    assert _document_nodes(bundle, "scoped.html") == []
    ((_, status, _),) = ungraph.bulk_ingest_documents(
        [folder / "scoped.html"], saber_id="s1", **OPTIONS
    )
    assert status == "ok"
    assert "\n".join(_texts(bundle, "scoped.html")).count("celda_uno") == 1
    for name, nodes in others.items():
        assert _document_nodes(bundle, name) == nodes
