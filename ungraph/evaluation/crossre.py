"""
Cargador del formato CrossRE / Multi-CrossRE para ``ungraph.evaluation.extraction_metrics``.

CrossRE (https://github.com/mainlp/CrossRE, GPL-3.0) anota oraciones de seis dominios
(noticias, política, ciencias naturales, música, literatura e IA) con entidades tipadas y
*todas* las relaciones entre ellas (17 tipos). Multi-CrossRE trae traducciones a 26
idiomas, entre ellos español, con las anotaciones proyectadas. Cada línea JSON tiene
``doc_key``, ``sentence`` (tokens), ``ner`` (``[inicio, fin, tipo]``, fin inclusivo) y
``relations`` (``[h_ini, h_fin, t_ini, t_fin, tipo, explicación, ...]``).

Como la anotación es exhaustiva dentro de cada oración, la precisión medida es
significativa (a diferencia de los corpus alineados con Wikidata). Ungraph no distribuye
los datos.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Mapping, Optional, Union

from ungraph.domain.entities.chunk import Chunk
from ungraph.evaluation.extraction_metrics import GoldDocument, GoldEntity, GoldRelation


def _span_text(raw: Mapping[str, Any], start: int, end: int) -> str:
    text = raw.get("sentence-detokenized")
    spans = raw.get("token2charspan")
    if text and spans and end < len(spans):
        return str(text)[spans[start][0] : spans[end][1]].strip()
    return " ".join(raw["sentence"][start : end + 1])


def crossre_document(raw: Mapping[str, Any], *, doc_id: Optional[str] = None) -> GoldDocument:
    """Convierte una oración CrossRE en ``GoldDocument`` (una entidad por mención)."""
    did = str(doc_id or raw.get("doc_key", ""))
    text = str(raw.get("sentence-detokenized") or " ".join(raw.get("sentence", [])))
    entities = {}
    for start, end, etype in raw.get("ner", []):
        key = f"{did}:{start}-{end}"
        entities[key] = GoldEntity(id=key, mentions=(_span_text(raw, start, end),), type=etype)
    relations = []
    for rel in raw.get("relations", []):
        hs, he, ts, te, rtype = rel[:5]
        head, tail = f"{did}:{hs}-{he}", f"{did}:{ts}-{te}"
        for key, (s, e) in ((head, (hs, he)), (tail, (ts, te))):
            entities.setdefault(key, GoldEntity(id=key, mentions=(_span_text(raw, s, e),)))
        relations.append(GoldRelation(head=head, tail=tail, type=str(rtype)))
    return GoldDocument(doc_id=did, text=text, entities=list(entities.values()), relations=relations)


def load_crossre(
    path: Union[str, Path], *, limit: Optional[int] = None, offset: int = 0
) -> List[GoldDocument]:
    """Lee un archivo CrossRE (una oración JSON por línea)."""
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    end = None if limit is None else offset + limit
    return [crossre_document(r, doc_id=r.get("doc_key") or f"{Path(path).stem}-{i}") for i, r in
            enumerate(rows[offset:end], start=offset)]


def document_to_chunk(doc: GoldDocument) -> Chunk:
    return Chunk(
        id=doc.doc_id,
        page_content=doc.text,
        metadata={"filename": doc.doc_id, "source": "crossre"},
        chunk_id_consecutive=0,
        is_unitary=True,
        source_document_uid=doc.doc_id,
    )
