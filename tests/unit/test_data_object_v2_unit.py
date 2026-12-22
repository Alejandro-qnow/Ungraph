"""Unit: DataObjectDocument v2 como formato de intercambio extensible.

Verifica capas derivadas (embeddings/inference/quality), la bolsa de extensiones
abierta, el round-trip JSON y la retrocompatibilidad con archivos v1.
"""

from __future__ import annotations

import pytest

from ungraph.domain.entities.data_object_document import (
    Block,
    BlockKind,
    DataObjectDocument,
    DetectedEntity,
    EmbeddingRecord,
    EmbeddingSet,
    Extractor,
    InferenceSet,
    InferredRelation,
    Source,
    embeddings_signature,
)

pytestmark = pytest.mark.unit


def _doc() -> DataObjectDocument:
    return DataObjectDocument(
        doc_id="d1",
        source=Source(uri="x.pdf", media_type="pdf", sha256="abc"),
        extractor=Extractor(name="test"),
        n_pages=1,
        blocks=[
            Block(
                "p1", BlockKind.PARAGRAPH, "feature vectors phi(x).", page=1, order=0
            ),
        ],
    ).recompute_offsets()


def test_v1_file_loads_without_derived_layers():
    """Un dict estilo v1 (sin embeddings/inference/extensions) carga con defaults vacíos."""
    v1 = {
        "doc_id": "old",
        "source": {"uri": "y.pdf"},
        "extractor": {"name": "docling"},
        "n_pages": 1,
        "pages": [{"number": 1}],
        "blocks": [
            {"id": "b", "kind": "paragraph", "text": "hola", "page": 1, "order": 0}
        ],
        "schema_version": "data_object/v1",
    }
    dod = DataObjectDocument.from_dict(v1)
    assert dod.schema_version == "data_object/v1"  # se preserva, no se fuerza
    assert dod.embeddings == [] and dod.inference == []
    assert dod.quality == {} and dod.extensions == {}


def test_embeddings_roundtrip_and_signature_lookup():
    dod = _doc()
    emb = EmbeddingSet(
        model="all-MiniLM-L6-v2",
        strategy="section",
        chunk_size=1500,
        encoder_info="sbert",
        records=[
            EmbeddingRecord(
                char_start=0, char_end=23, vector=[0.1, 0.2], dims=2, order=1, page=1
            )
        ],
    )
    dod.add_embeddings(emb)

    dod2 = DataObjectDocument.from_json(dod.to_json())
    got = dod2.get_embeddings(
        model="all-MiniLM-L6-v2", strategy="section", chunk_size=1500
    )
    assert got is not None
    assert got.records[0].vector == [0.1, 0.2]
    assert got.signature() == embeddings_signature("all-MiniLM-L6-v2", "section", 1500)
    # firma que no existe → None
    assert (
        dod2.get_embeddings(model="other", strategy="section", chunk_size=1500) is None
    )


def test_add_embeddings_replaces_same_signature():
    dod = _doc()
    dod.add_embeddings(EmbeddingSet(model="m", strategy="section", chunk_size=1500))
    dod.add_embeddings(
        EmbeddingSet(
            model="m",
            strategy="section",
            chunk_size=1500,
            records=[EmbeddingRecord(0, 1, [1.0], 1)],
        )
    )
    assert len(dod.embeddings) == 1  # reemplazo por firma
    assert len(dod.embeddings[0].records) == 1
    # firma distinta convive
    dod.add_embeddings(EmbeddingSet(model="m", strategy="window", chunk_size=1000))
    assert len(dod.embeddings) == 2


def test_inference_layer_roundtrip_by_family():
    dod = _doc()
    inf = InferenceSet(
        family="llm",
        entities=[
            DetectedEntity(
                name="feature vectors", type="CONCEPT", char_start=0, char_end=15
            )
        ],
        relations=[
            InferredRelation(
                subject="phi(x)",
                predicate="CALLED",
                object="feature vectors",
                confidence=1.0,
            )
        ],
        facts=[
            {
                "id": "f1",
                "subject": "c1",
                "predicate": "MENTIONS",
                "object": "feature vectors",
            }
        ],
    )
    dod.add_inference(inf)

    dod2 = DataObjectDocument.from_json(dod.to_json())
    got = dod2.get_inference("LLM")  # case-insensitive
    assert got is not None
    assert got.relations[0].object == "feature vectors"
    assert got.facts[0]["object"] == "feature vectors"
    assert dod2.get_inference("ner") is None


def test_extension_bag_arbitrary_section():
    dod = _doc()
    dod.put_extension("Entidades_Detectadas", ["phi(x)", "feature vectors"])
    dod.set_quality({"chunking_quality_score": 0.87, "n_blocks": 1})

    dod2 = DataObjectDocument.from_json(dod.to_json())
    assert dod2.has_extension("Entidades_Detectadas")
    assert dod2.get_extension("Entidades_Detectadas") == ["phi(x)", "feature vectors"]
    assert dod2.quality["chunking_quality_score"] == 0.87
    assert dod2.get_extension("noexiste", default=[]) == []


def test_put_extension_rejects_empty_name():
    with pytest.raises(ValueError):
        _doc().put_extension("", 123)
