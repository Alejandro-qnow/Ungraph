"""
Cargador del formato RED^FM / SRED^FM (Babelscape) para
``ungraph.evaluation.extraction_metrics``.

RED^FM (https://huggingface.co/datasets/Babelscape/REDFM, CC BY-SA 4.0) trae pasajes de
Wikipedia en varios idiomas (entre ellos español) con entidades enlazadas a Wikidata y
relaciones tipadas validadas por anotadores humanos. Cada línea JSONL tiene ``docid``,
``title``, ``text``, ``entities`` (``surfaceform``, ``uri``, ``boundaries``, ``type``) y
``relations`` (``subject``, ``predicate`` con ``surfaceform`` y ``uri``, ``object``).

Ungraph no distribuye los datos. Dos cosas a tener en cuenta al medir:

- Las relaciones anotadas son las que se alinearon con Wikidata y se validaron: no son
  exhaustivas. La cobertura es una buena medida; la precisión es una cota inferior.
- No hay oraciones de evidencia anotadas: solo se mide si la evidencia es literal.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

from ungraph.domain.entities.chunk import Chunk
from ungraph.evaluation.extraction_metrics import GoldDocument, GoldEntity, GoldRelation


def _entity_key(ent: Mapping[str, Any]) -> str:
    uri = str(ent.get("uri") or "")
    if uri and uri != "None":
        return uri
    return "sf:" + str(ent.get("surfaceform", "")).strip().lower()


def redfm_document(raw: Mapping[str, Any], *, min_true_votes: int = 0) -> GoldDocument:
    """Convierte un registro RED^FM a ``GoldDocument``.

    Las menciones con el mismo ``uri`` de Wikidata forman una sola entidad. Con
    ``min_true_votes`` se descartan relaciones con menos votos humanos a favor.
    """
    doc_id = str(raw.get("docid") or raw.get("title") or "")
    groups: Dict[str, Dict[str, Any]] = {}

    def add(ent: Mapping[str, Any]) -> str:
        key = _entity_key(ent)
        g = groups.setdefault(key, {"mentions": [], "type": ent.get("type")})
        sf = str(ent.get("surfaceform", "")).strip()
        if sf and sf not in g["mentions"]:
            g["mentions"].append(sf)
        return key

    for ent in raw.get("entities", []):
        add(ent)
    relations: List[GoldRelation] = []
    for rel in raw.get("relations", []):
        if (rel.get("answer_true") or 0) < min_true_votes:
            continue
        head, tail = add(rel["subject"]), add(rel["object"])
        rtype = str((rel.get("predicate") or {}).get("surfaceform", ""))
        relations.append(
            GoldRelation(head=f"{doc_id}:{head}", tail=f"{doc_id}:{tail}", type=rtype)
        )

    entities = [
        GoldEntity(id=f"{doc_id}:{k}", mentions=tuple(g["mentions"]), type=g["type"])
        for k, g in groups.items()
    ]
    return GoldDocument(
        doc_id=doc_id,
        text=str(raw.get("text", "")),
        entities=entities,
        relations=relations,
        title=str(raw.get("title", "")),
    )


def load_redfm(
    path: Union[str, Path],
    *,
    limit: Optional[int] = None,
    offset: int = 0,
    min_true_votes: int = 0,
) -> List[GoldDocument]:
    """Lee un archivo JSONL de RED^FM; ``offset``/``limit`` toman una porción fija."""
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    end = None if limit is None else offset + limit
    return [redfm_document(r, min_true_votes=min_true_votes) for r in rows[offset:end]]


def redfm_relation_types(docs: List[GoldDocument]) -> List[str]:
    """Tipos de relación presentes en los documentos (para armar un esquema)."""
    return sorted({r.type for d in docs for r in d.relations})


def document_to_chunk(doc: GoldDocument) -> Chunk:
    """Un pasaje RED^FM es corto: entra entero como un solo chunk."""
    return Chunk(
        id=doc.doc_id,
        page_content=doc.text,
        metadata={"filename": doc.doc_id, "title": doc.title, "source": "redfm"},
        chunk_id_consecutive=0,
        is_unitary=True,
        source_document_uid=doc.doc_id,
    )
