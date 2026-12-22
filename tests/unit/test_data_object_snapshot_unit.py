"""Unit: snapshot ETI ↔ DataObjectDocument (captura B + reconstrucción C).

Sin Neo4j: verifica que capturar embeddings + inferencia al Data Object y luego
reconstruir los objetos ingeribles preserva embeddings y re-vincula la provenance
de los facts por char span (ciclo wipe→recrear sin re-embeddear/re-inferir).
"""

from __future__ import annotations

import pytest

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.data_object_document import (
    Block,
    BlockKind,
    DataObjectDocument,
    Extractor,
    Source,
)
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.relation import Relation
from ungraph.utils.data_object_rechunker import rechunk
from ungraph.utils.data_object_snapshot import (
    build_ingestibles_from_snapshot,
    capture_layers,
)

pytestmark = pytest.mark.unit

MODEL = "all-MiniLM-L6-v2"


def _doc() -> DataObjectDocument:
    blocks = [
        Block(
            "b0",
            BlockKind.PARAGRAPH,
            "Support vector machines classify data.",
            page=1,
            order=0,
        ),
        Block(
            "b1",
            BlockKind.PARAGRAPH,
            "Quantum kernels map to Hilbert space.",
            page=2,
            order=1,
        ),
    ]
    return DataObjectDocument(
        doc_id="paperX",
        source=Source(uri="x.pdf", media_type="pdf"),
        extractor=Extractor(name="test"),
        n_pages=2,
        blocks=blocks,
    ).recompute_offsets()


def _chunks_from(dod: DataObjectDocument) -> list[Chunk]:
    """Chunks estilo ingesta (block strategy) con embeddings falsos anclados por span."""
    pieces = rechunk(dod, strategy="block", chunk_size=1000)
    chunks = []
    for i, p in enumerate(pieces, start=1):
        ch = Chunk(
            id=f"vol-uuid-{i}",  # id volátil (uuid); el snapshot NO debe depender de él
            page_content=p.text,
            metadata={
                "char_start": p.char_start,
                "char_end": p.char_end,
                "page_number": p.page_start,
            },
            chunk_id_consecutive=i,
            embeddings=[float(i), float(i) + 0.5],
            embeddings_dimensions=2,
            embedding_encoder_info="sbert-test",
        )
        chunks.append(ch)
    return chunks


def test_capture_then_rebuild_roundtrip_preserves_embeddings_and_provenance():
    dod = _doc()
    chunks = _chunks_from(dod)
    # Fact MENTIONS anclado al chunk 0 (su provenance_ref = id volátil del chunk 0).
    fact = Fact(
        id="f1",
        subject=chunks[0].id,
        predicate="MENTIONS",
        object="support vector machines",
        confidence=0.9,
        provenance_ref=chunks[0].id,
        object_entity_type="CONCEPT",
    )
    rel = Relation(
        id="r1",
        source_entity_id="e_svm",
        target_entity_id="e_data",
        relation_type="CLASSIFIES",
        confidence=1.0,
        provenance_ref=chunks[0].id,
        source_entity_name="support vector machines",
        target_entity_name="data",
    )

    capture_layers(
        dod,
        model=MODEL,
        strategy="block",
        chunk_size=1000,
        chunk_overlap=200,
        family="llm",
        chunks=chunks,
        facts=[fact],
        relations=[rel],
        quality={"chunking_quality_score": 0.9},
    )

    # Serializa y recarga (formato de intercambio) antes de reconstruir.
    dod2 = DataObjectDocument.from_json(dod.to_json())
    assert dod2.get_extension("Entidades_Detectadas") == ["support vector machines"]
    assert dod2.quality["chunking_quality_score"] == 0.9

    r_chunks, r_facts, r_relations = build_ingestibles_from_snapshot(
        dod2,
        family="llm",
        model=MODEL,
        strategy="block",
        chunk_size=1000,
        chunk_overlap=200,
    )

    # Embeddings re-adjuntados por char span (no recomputados).
    assert r_chunks[0].embeddings == [1.0, 1.5]
    assert r_chunks[1].embeddings == [2.0, 2.5]
    assert r_chunks[0].embedding_encoder_info == "sbert-test"

    # Chunk id determinista (no el uuid original).
    assert (
        r_chunks[0].id
        == f"paperX::{r_chunks[0].metadata['char_start']}-{r_chunks[0].metadata['char_end']}"
    )

    # Fact re-vinculado al NUEVO chunk id por char span; subject = chunk (MENTIONS).
    assert len(r_facts) == 1
    assert r_facts[0].provenance_ref == r_chunks[0].id
    assert r_facts[0].subject == r_chunks[0].id
    assert r_facts[0].object == "support vector machines"

    # Relation preservada con nombres de entidad.
    assert len(r_relations) == 1
    assert r_relations[0].source_entity_name == "support vector machines"
    assert r_relations[0].relation_type == "CLASSIFIES"
    assert r_relations[0].extraction_method == "llm"


def test_rebuild_degrades_without_layers():
    """Sin EmbeddingSet ni InferenceSet: chunks sin embeddings, sin facts/relations."""
    dod = _doc()
    chunks, facts, relations = build_ingestibles_from_snapshot(
        dod, family="ner", model=MODEL, strategy="block", chunk_size=1000
    )
    assert len(chunks) == 2
    assert all(c.embeddings is None for c in chunks)
    assert facts == [] and relations == []


def test_self_relation_and_empty_object_skipped():
    dod = _doc()
    chunks = _chunks_from(dod)
    self_rel = Relation(
        id="r2",
        source_entity_id="e_a",
        target_entity_id="e_b",
        relation_type="REL",
        confidence=1.0,
        provenance_ref=chunks[0].id,
        source_entity_name="same",
        target_entity_name="different",
    )
    capture_layers(
        dod,
        model=MODEL,
        strategy="block",
        chunk_size=1000,
        chunk_overlap=0,
        family="ner",
        chunks=chunks,
        relations=[self_rel],
    )
    # Fuerza que subject==object en el snapshot para probar el skip en la reconstrucción.
    dod.get_inference("ner").relations[0].object = "same"
    _, _, r_relations = build_ingestibles_from_snapshot(
        dod, family="ner", model=MODEL, strategy="block", chunk_size=1000
    )
    assert r_relations == []  # self-relation descartada
