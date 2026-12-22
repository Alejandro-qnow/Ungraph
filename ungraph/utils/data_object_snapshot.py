"""
Snapshot ETI ↔ DataObjectDocument (captura B / reconstrucción C).

Convierte el Data Object en un **snapshot autosuficiente del grafo**: captura
embeddings + capa de inferencia (Facts/Relations/Entities) + quality, anclados a
spans de carácter sobre ``canonical_text()``; y reconstruye los objetos de dominio
ingeribles (Chunk/Fact/Relation) SIN re-embeddear ni re-inferir.

El anclaje por char span es la clave: ``rechunk`` es determinista, así que los
mismos ``(char_start, char_end)`` sirven de clave estable para volver a unir
embeddings y provenance de facts tras un wipe.

Puro: solo consume el contrato de dominio + entidades; sin Neo4j ni frameworks.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ungraph.domain.entities.data_object_document import (
    SCHEMA_VERSION,
    DataObjectDocument,
    DetectedEntity,
    EmbeddingRecord,
    EmbeddingSet,
    InferenceSet,
    InferredRelation,
)
from ungraph.utils.data_object_rechunker import DEFAULT_EXCLUDE, rechunk


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _gen(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


# --------------------------------------------------------------------------- #
# B — Captura: objetos de dominio (en ingesta) → capas del Data Object
# --------------------------------------------------------------------------- #
def capture_layers(
    dod: DataObjectDocument,
    *,
    model: str,
    strategy: str,
    chunk_size: Optional[int],
    chunk_overlap: Optional[int],
    family: str,
    chunks: Sequence[Any],
    facts: Optional[Sequence[Any]] = None,
    relations: Optional[Sequence[Any]] = None,
    quality: Optional[Dict[str, Any]] = None,
) -> DataObjectDocument:
    """
    Vuelca embeddings + inferencia + quality al Data Object (mutación in-place).

    ``chunks`` son ``Chunk`` de dominio con ``embeddings`` y
    ``metadata['char_start'/'char_end']``; ``facts``/``relations`` son ``Fact``/
    ``Relation``. La provenance de cada fact/relation se resuelve a su span de
    char via el ``chunk`` de ``provenance_ref`` (desacopla del chunk_id volátil).
    """
    id_to_span: Dict[str, Tuple[Optional[int], Optional[int]]] = {}
    records: List[EmbeddingRecord] = []
    for ch in chunks:
        cs = ch.metadata.get("char_start")
        ce = ch.metadata.get("char_end")
        id_to_span[ch.id] = (cs, ce)
        if ch.embeddings:
            records.append(
                EmbeddingRecord(
                    char_start=int(cs or 0),
                    char_end=int(ce or 0),
                    vector=list(ch.embeddings),
                    dims=int(ch.embeddings_dimensions or len(ch.embeddings)),
                    order=ch.chunk_id_consecutive,
                    page=ch.metadata.get("page_number"),
                )
            )
    if records:
        dod.add_embeddings(
            EmbeddingSet(
                model=model,
                strategy=strategy,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                encoder_info=(getattr(chunks[0], "embedding_encoder_info", "") or "") if chunks else "",
                created_at=_now(),
                records=records,
            )
        )

    facts = list(facts or [])
    relations = list(relations or [])
    ent_types: Dict[str, str] = {}
    fact_dicts: List[Dict[str, Any]] = []
    for f in facts:
        span = id_to_span.get(f.provenance_ref, (None, None))
        fact_dicts.append(
            {
                "id": f.id,
                "subject": f.subject,
                "predicate": f.predicate,
                "object": f.object,
                "confidence": f.confidence,
                "curation_state": getattr(f, "curation_state", "Extracted"),
                "object_entity_type": getattr(f, "object_entity_type", None),
                "provenance_char_start": span[0],
                "provenance_char_end": span[1],
            }
        )
        if f.predicate == "MENTIONS" and getattr(f, "object_entity_type", None):
            ent_types[f.object] = f.object_entity_type

    rel_objs: List[InferredRelation] = []
    for r in relations:
        span = id_to_span.get(r.provenance_ref, (None, None))
        rel_objs.append(
            InferredRelation(
                subject=(r.source_entity_name or "").strip(),
                predicate=r.relation_type,
                object=(r.target_entity_name or "").strip(),
                confidence=r.confidence,
                provenance_char_start=span[0],
                provenance_char_end=span[1],
            )
        )

    entities = [DetectedEntity(name=n, type=t) for n, t in sorted(ent_types.items())]
    if fact_dicts or rel_objs or entities:
        dod.add_inference(
            InferenceSet(
                family=family,
                entities=entities,
                relations=rel_objs,
                facts=fact_dicts,
                params={"strategy": strategy, "chunk_size": chunk_size},
                created_at=_now(),
            )
        )

    names = sorted(
        {f.object for f in facts if f.predicate == "MENTIONS"} | {e.name for e in entities}
    )
    if names:
        dod.put_extension("Entidades_Detectadas", names)
    if quality:
        dod.set_quality(quality)
    # Al llevar capas derivadas, el contrato pasa a ser v2.
    dod.schema_version = SCHEMA_VERSION
    return dod


# --------------------------------------------------------------------------- #
# C — Reconstrucción: capas del Data Object → objetos ingeribles (sin re-inferir)
# --------------------------------------------------------------------------- #
def _deterministic_chunk_id(doc_id: str, char_start: int, char_end: int) -> str:
    """ID estable por span → permite re-unir provenance tras recrear el grafo."""
    return f"{doc_id}::{char_start}-{char_end}"


def build_ingestibles_from_snapshot(
    dod: DataObjectDocument,
    *,
    family: str,
    model: str,
    strategy: str,
    chunk_size: Optional[int],
    chunk_overlap: Optional[int] = 200,
    filename: Optional[str] = None,
    exclude_kinds: Sequence[Any] = DEFAULT_EXCLUDE,
) -> Tuple[List[Any], List[Any], List[Any]]:
    """
    Devuelve ``(chunks, facts, relations)`` listos para persistir, con embeddings
    del snapshot ya adjuntos y provenance de facts re-vinculada por char span.

    No re-embeddea ni re-infiere: el coste es solo re-chunkear (determinista) y
    persistir. Si falta la ``EmbeddingSet`` o la ``InferenceSet``, degrada
    (chunks sin embeddings / sin facts) en vez de fallar.
    """
    from ungraph.domain.entities.chunk import Chunk
    from ungraph.domain.entities.fact import Fact
    from ungraph.domain.entities.relation import Relation

    pieces = rechunk(
        dod,
        strategy=strategy,
        chunk_size=chunk_size or 1000,
        chunk_overlap=chunk_overlap or 0,
        exclude_kinds=exclude_kinds,
    )
    filename = filename or f"{dod.doc_id}.md"

    emb_set = dod.get_embeddings(model=model, strategy=strategy, chunk_size=chunk_size)
    emb_by_span: Dict[Tuple[int, int], EmbeddingRecord] = {
        (r.char_start, r.char_end): r for r in (emb_set.records if emb_set else [])
    }

    chunks: List[Any] = []
    intervals: List[Tuple[int, int, Any]] = []
    for i, p in enumerate(pieces, start=1):
        cid = _deterministic_chunk_id(dod.doc_id, p.char_start, p.char_end)
        ch = Chunk(
            id=cid,
            page_content=p.text,
            metadata={
                "filename": filename,
                "file_type": "markdown",
                "page_number": int(p.page_start or 1),
                "page_end": int(p.page_end or p.page_start or 1),
                "section_path": p.section_path,
                "char_start": p.char_start,
                "char_end": p.char_end,
                "chunk_strategy": p.strategy,
                "doc_id": dod.doc_id,
                "source_document_uid": dod.doc_id,
            },
            chunk_id_consecutive=i,
        )
        ch.source_document_uid = dod.doc_id
        ch.source_parent_uids = [dod.doc_id]
        rec = emb_by_span.get((p.char_start, p.char_end))
        if rec and rec.vector:
            ch.embeddings = list(rec.vector)
            ch.embeddings_dimensions = rec.dims or len(rec.vector)
            ch.embedding_encoder_info = emb_set.encoder_info if emb_set else None
        chunks.append(ch)
        intervals.append((p.char_start, p.char_end, ch))

    def _chunk_for_span(s: Optional[int], e: Optional[int]) -> Optional[Any]:
        if not intervals:
            return None
        if s is None or e is None:
            return chunks[0]
        for cs, ce, ch in intervals:  # contención exacta
            if cs <= s and e <= ce:
                return ch
        best, best_ov = None, -1  # fallback: mayor solape
        for cs, ce, ch in intervals:
            ov = min(ce, e) - max(cs, s)
            if ov > best_ov:
                best, best_ov = ch, ov
        return best

    inf = dod.get_inference(family)
    facts: List[Any] = []
    relations: List[Any] = []
    if inf is not None:
        for fd in inf.facts:
            ch = _chunk_for_span(fd.get("provenance_char_start"), fd.get("provenance_char_end"))
            if ch is None:
                continue
            predicate = str(fd.get("predicate") or "MENTIONS")
            subject = ch.id if predicate == "MENTIONS" else str(fd.get("subject") or ch.id)
            obj = str(fd.get("object") or "").strip()
            if not obj:
                continue
            try:
                facts.append(
                    Fact(
                        id=str(fd.get("id") or _gen("fact")),
                        subject=subject,
                        predicate=predicate,
                        object=obj,
                        confidence=float(fd.get("confidence") if fd.get("confidence") is not None else 1.0),
                        provenance_ref=ch.id,
                        object_entity_type=fd.get("object_entity_type"),
                        curation_state=str(fd.get("curation_state") or "Extracted"),
                    )
                )
            except ValueError:
                continue

        for rel in inf.relations:
            s = (rel.subject or "").strip()
            o = (rel.object or "").strip()
            if not s or not o or s == o:
                continue
            ch = _chunk_for_span(rel.provenance_char_start, rel.provenance_char_end)
            prov = ch.id if ch is not None else dod.doc_id
            try:
                relations.append(
                    Relation(
                        id=_gen("rel"),
                        source_entity_id=f"{s}_entity",
                        target_entity_id=f"{o}_entity",
                        relation_type=rel.predicate or "RELATED_TO",
                        confidence=float(rel.confidence if rel.confidence is not None else 1.0),
                        provenance_ref=prov or dod.doc_id,
                        source_entity_name=s,
                        target_entity_name=o,
                        extraction_method=family,
                    )
                )
            except ValueError:
                continue

    return chunks, facts, relations
