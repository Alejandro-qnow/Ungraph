"""
Cargador del formato DocRED (y de sus revisiones, como Re-DocRED) para
``ungraph.evaluation.extraction_metrics``.

El formato (ver https://github.com/thunlp/DocRED): cada documento trae ``title``,
``sents`` (oraciones tokenizadas), ``vertexSet`` (entidades como listas de menciones con
``name``, ``sent_id``, ``pos`` y ``type``) y ``labels`` (relaciones ``h``→``t`` con un id
de propiedad de Wikidata en ``r`` y, opcionalmente, ``evidence``: índices de oraciones).

Ungraph no distribuye los datos: este módulo lee archivos JSON que el usuario descarga.
Los tipos de entidad de DocRED son ``PER``, ``ORG``, ``LOC``, ``TIME``, ``NUM`` y
``MISC``; ``docred_entity_type`` traduce los tipos que emiten los extractores de Ungraph
(spaCy, GLiNER, LLM) a esas seis clases.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from ungraph.domain.entities.chunk import Chunk
from ungraph.evaluation.extraction_metrics import GoldDocument, GoldEntity, GoldRelation

DOCRED_ENTITY_TYPES = ("PER", "ORG", "LOC", "TIME", "NUM", "MISC")

# Etiquetas en lenguaje natural para extractores zero-shot (GLiNER, LLM).
DOCRED_TYPE_LABELS: Dict[str, str] = {
    "PER": "person",
    "ORG": "organization",
    "LOC": "location",
    "TIME": "date",
    "NUM": "number",
    "MISC": "miscellaneous entity",
}

_TYPE_ALIASES: Dict[str, str] = {
    # personas
    "PER": "PER", "PERSON": "PER", "PEOPLE": "PER", "HUMAN": "PER",
    # organizaciones
    "ORG": "ORG", "ORGANIZATION": "ORG", "ORGANISATION": "ORG", "COMPANY": "ORG",
    "INSTITUTION": "ORG", "NORP": "ORG",
    # lugares
    "LOC": "LOC", "LOCATION": "LOC", "GPE": "LOC", "PLACE": "LOC", "COUNTRY": "LOC",
    "CITY": "LOC", "FAC": "LOC", "FACILITY": "LOC",
    # tiempo
    "TIME": "TIME", "DATE": "TIME", "YEAR": "TIME",
    # números
    "NUM": "NUM", "NUMBER": "NUM", "CARDINAL": "NUM", "QUANTITY": "NUM", "MONEY": "NUM",
    "PERCENT": "NUM", "ORDINAL": "NUM",
    # resto
    "MISC": "MISC", "MISCELLANEOUS": "MISC", "MISCELLANEOUS ENTITY": "MISC",
    "EVENT": "MISC", "WORK_OF_ART": "MISC", "WORK OF ART": "MISC", "PRODUCT": "MISC",
    "LAW": "MISC", "LANGUAGE": "MISC",
}


def docred_entity_type(raw: str) -> Optional[str]:
    """Traduce un tipo de entidad de un extractor a una de las seis clases de DocRED
    (None si no hay equivalencia)."""
    key = re.sub(r"[_\-]+", " ", (raw or "").strip().upper())
    return _TYPE_ALIASES.get(key) or _TYPE_ALIASES.get(key.replace(" ", "_"))


_NO_SPACE_BEFORE = re.compile(r"\s+([,.;:!?%)\]}'’]|n't|'s|'re|'ve|'ll|'d|'m)")
_NO_SPACE_AFTER = re.compile(r"([(\[{$])\s+")
_QUOTED = re.compile(r'"\s+(.*?)\s+"')


def detokenize(tokens: Sequence[str]) -> str:
    """Une tokens en texto legible (sin espacio antes de signos ni dentro de comillas)."""
    s = " ".join(tokens)
    s = _NO_SPACE_BEFORE.sub(r"\1", s)
    s = _NO_SPACE_AFTER.sub(r"\1", s)
    s = _QUOTED.sub(r'"\1"', s)
    return s.replace("-LRB-", "(").replace("-RRB-", ")")


def docred_document(
    raw: Mapping[str, Any],
    *,
    doc_id: str,
    rel_info: Optional[Mapping[str, str]] = None,
) -> GoldDocument:
    """Convierte un documento DocRED a ``GoldDocument``.

    Las menciones se reconstruyen desde los tokens (``sents`` + ``pos``) con la misma
    ``detokenize`` que el texto, para que coincidan literalmente. Con ``rel_info`` el
    tipo de relación es el nombre (``"country of citizenship"``); sin él, el id (``P27``).
    """
    sents_tok: List[List[str]] = [list(s) for s in raw.get("sents", [])]
    sentences = [detokenize(s) for s in sents_tok]
    entities: List[GoldEntity] = []
    for i, mentions in enumerate(raw.get("vertexSet", [])):
        names: List[str] = []
        for m in mentions:
            sid, pos = m.get("sent_id"), m.get("pos")
            if isinstance(sid, int) and pos and 0 <= sid < len(sents_tok):
                names.append(detokenize(sents_tok[sid][pos[0]:pos[1]]))
            elif m.get("name"):
                names.append(str(m["name"]))
        etype = mentions[0].get("type") if mentions else None
        entities.append(GoldEntity(id=f"{doc_id}:e{i}", mentions=tuple(dict.fromkeys(names)), type=etype))

    relations: List[GoldRelation] = []
    for lab in raw.get("labels", []):
        rid = str(lab.get("r", ""))
        rtype = (rel_info or {}).get(rid, rid)
        evidence = tuple(
            sentences[j] for j in (lab.get("evidence") or []) if isinstance(j, int) and 0 <= j < len(sentences)
        )
        relations.append(
            GoldRelation(head=f"{doc_id}:e{lab['h']}", tail=f"{doc_id}:e{lab['t']}", type=rtype, evidence=evidence)
        )

    return GoldDocument(
        doc_id=doc_id,
        text=" ".join(sentences),
        entities=entities,
        relations=relations,
        sentences=sentences,
        title=str(raw.get("title", "")),
    )


def load_rel_info(path: Union[str, Path]) -> Dict[str, str]:
    """Lee el diccionario id de propiedad → nombre (``rel_info.json`` de DocRED)."""
    with open(path, encoding="utf-8") as fh:
        return {str(k): str(v) for k, v in json.load(fh).items()}


def load_docred(
    path: Union[str, Path],
    *,
    rel_info: Optional[Mapping[str, str]] = None,
    limit: Optional[int] = None,
    offset: int = 0,
) -> List[GoldDocument]:
    """Lee un archivo DocRED (lista JSON de documentos). ``offset``/``limit`` toman una
    porción fija y reproducible, en el orden del archivo."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    stem = Path(path).stem
    end = None if limit is None else offset + limit
    return [
        docred_document(raw, doc_id=f"{stem}:{offset + i}", rel_info=rel_info)
        for i, raw in enumerate(data[offset:end])
    ]


def document_to_chunk(doc: GoldDocument) -> Chunk:
    """Un documento DocRED es corto: entra entero como un solo chunk."""
    return Chunk(
        id=doc.doc_id,
        page_content=doc.text,
        metadata={"filename": doc.doc_id, "title": doc.title, "source": "docred"},
        chunk_id_consecutive=0,
        is_unitary=True,
        source_document_uid=doc.doc_id,
    )


def relation_type_from_rel_info(rel_info: Mapping[str, str]):
    """Devuelve un ``relation_type_map`` que traduce ids de Wikidata (``P27``) a nombres,
    y deja pasar los nombres tal cual."""

    def _map(raw: str) -> Optional[str]:
        return rel_info.get((raw or "").strip().upper()) or raw

    return _map
