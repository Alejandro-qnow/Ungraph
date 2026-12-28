"""
Implementación Neo4j de ``SaberRepository``: listar y borrar por saber.

Qué borra ``delete_saber`` (todo filtrado por ``saberId`` y, si se da, por los nombres
lógicos de ``documents``):

- ``(:Chunk {saberId})`` y, por cada uno: ``(:RetrievalChunk)`` vía ``HAS_RETRIEVAL_VIEW``;
  ``(:Fact)`` vía ``DERIVED_FROM`` cuando *todas* sus derivaciones apuntan a chunks borrados;
  relaciones ``Entity→Entity`` con ``provenance_ref`` en esos chunks.
- ``(:Entity)`` y ``(:Question)`` que esos chunks mencionaban y que quedan **sin ninguna
  relación** (salvo entidades ``Curated``/``Invalid``, que son decisión humana). Las que
  siguen enlazadas desde otro saber no se tocan: se comparten por nombre.
- ``(:Page {saberId})`` sin chunks y ``(:File {saberId})`` sin páginas.
- ``(:BibliographicArticle {saberId})`` (catálogo de duplicados).
- ``(:IngestClaim)`` con clave ``"<saber_id>::…"``: todos al borrar el saber entero; con
  ``documents``, solo los de los DOI de esos documentos.

No toca nada sin ``saberId``.

``delete_documents`` hace lo mismo con los documentos ingeridos **sin** saber, y no toca nada
que tenga ``saberId``.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence

from ungraph.domain.repositories.saber_repository import SaberRepository
from ungraph.domain.value_objects.document_identity import saber_claim_key
from ungraph.utils.graph_operations import graph_session

logger = logging.getLogger(__name__)

_BATCH = 500


_Q_CHUNK_IDS = """
MATCH (c:Chunk {saberId: $saber_id})
WHERE ($docs IS NULL OR c.filename IN $docs)
  AND ($keep_uid IS NULL OR coalesce(c.source_document_uid, '') <> $keep_uid)
RETURN c.chunk_id AS id
"""

_Q_DELETE_PROVENANCE_RELS = """
MATCH (:Entity)-[r]->(:Entity)
WHERE r.provenance_ref IN $ids
DELETE r
RETURN count(r) AS n
"""

_Q_MENTIONED = """
MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
WHERE c.chunk_id IN $ids
RETURN collect(DISTINCT e.name) AS names
"""

_Q_QUESTIONS = """
MATCH (q:Question)-[:HAS_QUESTION]->(c:Chunk)
WHERE c.chunk_id IN $ids
RETURN collect(DISTINCT q.text) AS texts
"""

_Q_DELETE_FACTS = """
MATCH (f:Fact)-[:DERIVED_FROM]->(c:Chunk)
WHERE c.chunk_id IN $ids
  AND NOT EXISTS {
    MATCH (f)-[:DERIVED_FROM]->(o:Chunk) WHERE NOT o.chunk_id IN $ids
  }
WITH DISTINCT f
DETACH DELETE f
RETURN count(f) AS n
"""

_Q_DELETE_RETRIEVAL = """
MATCH (c:Chunk)-[:HAS_RETRIEVAL_VIEW]->(v:RetrievalChunk)
WHERE c.chunk_id IN $ids
WITH DISTINCT v
DETACH DELETE v
RETURN count(v) AS n
"""

_Q_DELETE_CHUNKS = """
MATCH (c:Chunk)
WHERE c.chunk_id IN $ids
DETACH DELETE c
RETURN count(c) AS n
"""

_Q_DELETE_ORPHAN_ENTITIES = """
MATCH (e:Entity)
WHERE e.name IN $names
  AND NOT (e)--()
  AND NOT coalesce(e.curation_state, 'Extracted') IN ['Curated', 'Invalid']
DELETE e
RETURN count(e) AS n
"""

_Q_DELETE_ORPHAN_QUESTIONS = """
MATCH (q:Question)
WHERE q.text IN $texts AND NOT (q)--()
DELETE q
RETURN count(q) AS n
"""

_Q_DELETE_EMPTY_PAGES = """
MATCH (p:Page {saberId: $saber_id})
WHERE ($docs IS NULL OR p.filename IN $docs)
  AND NOT (p)-[:HAS_CHUNK]->()
DETACH DELETE p
RETURN count(p) AS n
"""

_Q_DELETE_EMPTY_FILES = """
MATCH (f:File {saberId: $saber_id})
WHERE ($docs IS NULL OR f.filename IN $docs)
  AND NOT (f)-[:CONTAINS]->()
DETACH DELETE f
RETURN count(f) AS n
"""

_Q_DELETE_CATALOG = """
MATCH (a:BibliographicArticle {saberId: $saber_id})
WHERE ($docs IS NULL OR a.canonical_filename IN $docs)
  AND ($keep_uid IS NULL OR a.document_uid <> $keep_uid)
DETACH DELETE a
RETURN count(a) AS n
"""

_Q_DELETE_CLAIMS = """
MATCH (l:IngestClaim)
WHERE l.claim_key STARTS WITH $prefix
DELETE l
RETURN count(l) AS n
"""

# Hasta la 0.2.1 la ingesta por lotes con DOI dejaba un claim que impide volver a ingerir.
_Q_DELETE_DOCUMENT_CLAIMS = """
MATCH (a:BibliographicArticle {saberId: $saber_id})
WHERE a.canonical_filename IN $docs AND a.doi_norm IS NOT NULL
MATCH (l:IngestClaim {claim_key: $prefix + a.doi_norm})
WITH DISTINCT l
DELETE l
RETURN count(l) AS n
"""

_Q_LIST_DOCUMENTS = """
MATCH (a:BibliographicArticle {saberId: $saber_id})
RETURN a.canonical_filename AS name, a.source_sha256 AS sha, a.ingested_at AS at
ORDER BY at ASC
"""


def _in_scope(query: str, saber_id: Optional[str]) -> str:
    """La misma consulta para un saber o, con ``saber_id=None``, para lo ingerido sin saber."""
    if saber_id is not None:
        return query
    unscoped, n = re.subn(
        r"\((\w+):(\w+) \{saberId: \$saber_id\}\)\nWHERE ",
        r"(\1:\2)\nWHERE \1.saberId IS NULL AND ",
        query,
    )
    if n != 1:  # sin el filtro borraría documentos de otros ámbitos
        raise RuntimeError("Query without a saber scope")
    return unscoped


def _count(tx, query: str, **params: Any) -> int:
    rec = tx.run(query, **params).single()
    if rec is None:
        return 0
    return int(rec["n"] or 0)


def _empty_counts() -> Dict[str, int]:
    return {
        "chunks": 0,
        "facts": 0,
        "relations": 0,
        "retrieval_chunks": 0,
        "entities": 0,
        "questions": 0,
        "pages": 0,
        "files": 0,
        "catalog": 0,
        "claims": 0,
    }


class Neo4jSaberRepository(SaberRepository):
    """Borrado y listado por saber sobre Neo4j."""

    def __init__(self, database: str = "neo4j", *, driver: Any = None) -> None:
        self.database = database
        self._driver = driver
        self._owns_driver = driver is None

    def _get_driver(self):
        if self._driver is None:
            self._driver = graph_session()
            self._owns_driver = True
        return self._driver

    def close(self) -> None:
        if self._driver is not None and self._owns_driver:
            self._driver.close()
        self._driver = None

    # ------------------------------------------------------------------ lectura
    def list_documents(self, saber_id: str) -> Dict[str, Optional[str]]:
        _require_saber(saber_id)
        with self._get_driver().session(database=self.database) as session:
            rows = session.execute_read(
                lambda tx: list(tx.run(_Q_LIST_DOCUMENTS, saber_id=saber_id))
            )
        return {r["name"]: r["sha"] for r in rows if r["name"] is not None}

    # ------------------------------------------------------------------ borrado
    def delete_saber(
        self,
        saber_id: str,
        documents: Optional[Sequence[str]] = None,
    ) -> Dict[str, int]:
        _require_saber(saber_id)
        docs = None if documents is None else sorted({str(d) for d in documents})
        if docs is not None and not docs:
            return _empty_counts()
        claims = self._release_document_claims(saber_id, docs) if docs else 0
        counts = self._delete(saber_id, docs=docs, keep_uid=None)
        counts["claims"] += claims
        if docs is None:
            with self._get_driver().session(database=self.database) as session:
                counts["claims"] += session.execute_write(
                    lambda tx: _count(
                        tx,
                        _Q_DELETE_CLAIMS,
                        prefix=saber_claim_key(saber_id, ""),
                    )
                )
        logger.info("delete_saber %s docs=%s → %s", saber_id, docs, counts)
        return counts

    def delete_documents(self, filenames: Sequence[str]) -> Dict[str, int]:
        docs = sorted({str(f) for f in filenames})
        if not docs:
            return _empty_counts()
        claims = self._release_document_claims(None, docs)
        counts = self._delete(None, docs=docs, keep_uid=None)
        counts["claims"] += claims
        logger.info("delete_documents docs=%s → %s", docs, counts)
        return counts

    def _release_document_claims(self, saber_id: Optional[str], docs: List[str]) -> int:
        """Libera los DOI de ``docs``. Va antes de borrar el catálogo, que es donde constan."""
        prefix = "" if saber_id is None else saber_claim_key(saber_id, "")
        with self._get_driver().session(database=self.database) as session:
            return session.execute_write(
                lambda tx: _count(
                    tx,
                    _in_scope(_Q_DELETE_DOCUMENT_CLAIMS, saber_id),
                    saber_id=saber_id,
                    docs=docs,
                    prefix=prefix,
                )
            )

    def prune_previous_versions(
        self,
        saber_id: str,
        logical_name: str,
        keep_document_uid: str,
    ) -> Dict[str, int]:
        _require_saber(saber_id)
        if not keep_document_uid:
            raise ValueError("keep_document_uid is required")
        return self._delete(saber_id, docs=[logical_name], keep_uid=keep_document_uid)

    def _delete(
        self,
        saber_id: Optional[str],
        *,
        docs: Optional[List[str]],
        keep_uid: Optional[str],
    ) -> Dict[str, int]:
        counts = _empty_counts()
        driver = self._get_driver()
        with driver.session(database=self.database) as session:
            ids: List[str] = session.execute_read(
                lambda tx: [
                    r["id"]
                    for r in tx.run(
                        _in_scope(_Q_CHUNK_IDS, saber_id),
                        saber_id=saber_id,
                        docs=docs,
                        keep_uid=keep_uid,
                    )
                    if r["id"] is not None
                ]
            )
            for start in range(0, len(ids), _BATCH):
                batch = ids[start : start + _BATCH]
                part = session.execute_write(lambda tx: self._delete_chunk_batch(tx, batch))
                for k, v in part.items():
                    counts[k] += v

            def _tail(tx) -> Dict[str, int]:
                params = {"saber_id": saber_id, "docs": docs}
                return {
                    "pages": _count(tx, _in_scope(_Q_DELETE_EMPTY_PAGES, saber_id), **params),
                    "files": _count(tx, _in_scope(_Q_DELETE_EMPTY_FILES, saber_id), **params),
                    "catalog": _count(
                        tx, _in_scope(_Q_DELETE_CATALOG, saber_id), keep_uid=keep_uid, **params
                    ),
                }

            for k, v in session.execute_write(_tail).items():
                counts[k] += v
        return counts

    @staticmethod
    def _delete_chunk_batch(tx, ids: List[str]) -> Dict[str, int]:
        rec = tx.run(_Q_MENTIONED, ids=ids).single()
        names = list(rec["names"]) if rec and rec["names"] else []
        rec = tx.run(_Q_QUESTIONS, ids=ids).single()
        texts = list(rec["texts"]) if rec and rec["texts"] else []
        out = {
            "relations": _count(tx, _Q_DELETE_PROVENANCE_RELS, ids=ids),
            "facts": _count(tx, _Q_DELETE_FACTS, ids=ids),
            "retrieval_chunks": _count(tx, _Q_DELETE_RETRIEVAL, ids=ids),
            "chunks": _count(tx, _Q_DELETE_CHUNKS, ids=ids),
            "entities": 0,
            "questions": 0,
        }
        if names:
            out["entities"] = _count(tx, _Q_DELETE_ORPHAN_ENTITIES, names=names)
        if texts:
            out["questions"] = _count(tx, _Q_DELETE_ORPHAN_QUESTIONS, texts=texts)
        return out


def _require_saber(saber_id: str) -> None:
    if not saber_id or not str(saber_id).strip():
        raise ValueError("saber_id is required")
