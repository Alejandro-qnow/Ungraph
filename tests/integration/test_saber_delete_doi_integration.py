"""Integration: la reserva del DOI (``IngestClaim``) no impide volver a ingerir un documento."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

import ungraph
from tests.migration.seed_legacy import FakeEncoder
from ungraph.application.dependencies import create_bulk_ingest_documents_use_case
from ungraph.domain.value_objects.document_identity import DocumentIdentity

pytestmark = pytest.mark.integration


@pytest.fixture
def ingest(neo4j_clean_bundle, monkeypatch):
    from ungraph.infrastructure.services import huggingface_embedding_service as hf

    monkeypatch.setattr(hf, "HuggingFaceEmbeddings", FakeEncoder)

    def run(path, doi, saber_id):
        bulk = create_bulk_ingest_documents_use_case(
            settings=neo4j_clean_bundle["settings"],
            database=neo4j_clean_bundle["database"],
            inference_mode="none",
        )
        try:
            identity = DocumentIdentity(saber_id=saber_id)
            ((_, status, detail),) = bulk.execute(
                [path],
                per_file_kwargs={path: {"doi": doi, "document_identity": identity}},
            )
        finally:
            bulk.close()
        return status, detail

    return run


@pytest.fixture
def cypher(neo4j_clean_bundle):
    def run(query, **params):
        with neo4j_clean_bundle["driver"].session(
            database=neo4j_clean_bundle["database"]
        ) as session:
            return session.run(query, **params).value()

    return run


CLAIM_KEYS = "MATCH (l:IngestClaim) RETURN l.claim_key AS k ORDER BY k"
TEXTS = "MATCH (c:Chunk {filename: $n}) RETURN c.page_content AS t"


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_deleting_documents_from_a_saber_releases_only_their_doi(
    cypher, ingest, tmp_path
):
    a = _write(tmp_path / "a.txt", "Documento A.")
    b = _write(tmp_path / "b.txt", "Documento B.")
    assert ingest(a, "10.1/a", "s1")[0] == "ok"
    assert ingest(b, "10.1/b", "s1")[0] == "ok"
    assert ingest(a, "10.1/a", "s2")[0] == "ok"
    # Hasta la 0.2.1 estas reservas se quedaban en el grafo.
    cypher(
        "UNWIND ['s1::10.1/a', 's1::10.1/b', 's2::10.1/a'] AS k "
        "CREATE (:IngestClaim {claim_key: k, holder: 'old', updatedAt: timestamp()})"
    )

    assert ungraph.delete_saber("s1", documents=["a.txt"])["claims"] == 1
    assert cypher(CLAIM_KEYS) == ["s1::10.1/b", "s2::10.1/a"]
    assert ingest(a, "10.1/a", "s1")[0] == "ok"


def test_changed_document_with_doi_replaces_the_previous_version(
    cypher, ingest, tmp_path
):
    a = _write(tmp_path / "a.txt", "Versión uno.")
    assert ingest(a, "10.1/a", "s1")[0] == "ok"
    assert ingest(a, "10.1/a", "s1") == ("skipped", "saber_document_unchanged")
    _write(a, "Versión dos.")
    assert ingest(a, "10.1/a", "s1")[0] == "ok"
    assert cypher(TEXTS, n="a.txt") == ["Versión dos."]
    assert cypher(CLAIM_KEYS) == []


@pytest.mark.parametrize("saber_id", [None, "s1"])
def test_retry_after_a_failure_and_duplicates_by_doi(
    cypher, ingest, tmp_path, monkeypatch, saber_id
):
    a = _write(tmp_path / "a.txt", "Documento A.")
    with monkeypatch.context() as m:
        m.setattr(
            "ungraph.application.use_cases.ingest_document.IngestDocumentUseCase.execute",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("transient")),
        )
        assert ingest(a, "10.1/a", saber_id) == ("error", "transient")
    assert ingest(a, "10.1/a", saber_id)[0] == "ok"

    other = _write(tmp_path / "other.txt", "Otro archivo con el mismo DOI.")
    status, reason = ingest(other, "10.1/a", saber_id)
    assert status == "skipped" and reason.endswith("doi_match")


def test_claim_blocks_other_holders_until_released_or_stale(cypher, neo4j_clean_bundle):
    from ungraph.infrastructure.repositories.neo4j_catalog_repository import (
        CLAIM_STALE_MS,
        Neo4jCatalogRepository,
    )

    catalog = Neo4jCatalogRepository(database=neo4j_clean_bundle["database"])
    try:
        assert catalog.try_claim_ingest("k", "one")
        assert catalog.try_claim_ingest("k", "one")
        assert not catalog.try_claim_ingest("k", "two")
        catalog.release_claim("k", "two")
        assert not catalog.try_claim_ingest("k", "two")
        catalog.release_claim("k", "one")
        assert catalog.try_claim_ingest("k", "two")
        cypher(
            "MATCH (l:IngestClaim) SET l.updatedAt = l.updatedAt - $ms",
            ms=CLAIM_STALE_MS + 1000,
        )
        assert catalog.try_claim_ingest("k", "three")
        assert not catalog.try_claim_ingest("k", "two")
    finally:
        catalog.close()


def test_only_one_concurrent_holder_gets_the_claim(cypher, neo4j_clean_bundle):
    from ungraph.infrastructure.repositories.neo4j_catalog_repository import (
        Neo4jCatalogRepository,
    )

    # Un grafo anterior puede no tener la restricción y sí claims repetidos.
    for name in cypher(
        "SHOW CONSTRAINTS YIELD name, labelsOrTypes "
        "WHERE labelsOrTypes = ['IngestClaim'] RETURN name"
    ):
        cypher(f"DROP CONSTRAINT `{name}`")
    cypher(
        "UNWIND [1, 2] AS i CREATE (:IngestClaim "
        "{claim_key: 'old', holder: toString(i), updatedAt: timestamp()})"
    )
    # Dos repositorios, como dos procesos distintos.
    catalogs = [Neo4jCatalogRepository(neo4j_clean_bundle["database"]) for _ in "ab"]
    try:
        with ThreadPoolExecutor(8) as pool:
            for turn in range(20):
                won = pool.map(
                    lambda i: catalogs[i % 2].try_claim_ingest(f"k{turn}", f"h{i}"),
                    range(8),
                )
                assert sum(won) == 1
    finally:
        for catalog in catalogs:
            catalog.close()
    assert cypher(CLAIM_KEYS).count("old") == 1
