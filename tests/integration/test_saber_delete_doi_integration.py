"""Integration: borrar un documento de un saber libera su DOI para volver a ingerirlo."""

from __future__ import annotations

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


def test_deleting_documents_from_a_saber_releases_only_their_doi(
    neo4j_clean_bundle, ingest, tmp_path
):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("Documento A.", encoding="utf-8")
    b.write_text("Documento B.", encoding="utf-8")
    assert ingest(a, "10.1/a", "s1")[0] == "ok"
    assert ingest(b, "10.1/b", "s1")[0] == "ok"
    assert ingest(a, "10.1/a", "s2")[0] == "ok"

    assert ungraph.delete_saber("s1", documents=["a.txt"])["claims"] == 1
    with neo4j_clean_bundle["driver"].session(
        database=neo4j_clean_bundle["database"]
    ) as session:
        keys = session.run(
            "MATCH (l:IngestClaim) RETURN l.claim_key AS k ORDER BY k"
        ).value()
    assert keys == ["s1::10.1/b", "s2::10.1/a"]
    assert ingest(a, "10.1/a", "s1")[0] == "ok"
