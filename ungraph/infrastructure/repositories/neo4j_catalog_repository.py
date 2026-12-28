"""Neo4j-backed catalog (:BibliographicArticle)."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from neo4j.exceptions import ClientError, Neo4jError

from ungraph.domain.repositories.catalog_repository import (
    BibliographicArticleRecord,
    CatalogRepository,
)
from ungraph.utils.graph_operations import graph_session

logger = logging.getLogger(__name__)

#: Un claim más viejo que esto (24 h) se considera abandonado.
CLAIM_STALE_MS = 24 * 60 * 60 * 1000


class Neo4jCatalogRepository(CatalogRepository):
    """Persist catalog rows for duplicate detection and bookkeeping."""

    def __init__(self, database: str = "neo4j") -> None:
        self.database = database
        self._driver = None
        self._claims_ready = False
        self._claims_lock = threading.Lock()

    def _get_driver(self):
        if self._driver is None:
            self._driver = graph_session()
        return self._driver

    def exists_with_sha256(self, source_sha256: str, *, saber_id: Optional[str] = None) -> bool:
        if saber_id is not None:
            q = """
            MATCH (a:BibliographicArticle {source_sha256: $sha, saberId: $saber_id})
            RETURN a LIMIT 1
            """
            return self._scalar(q, sha=source_sha256, saber_id=saber_id)
        q = """
        MATCH (a:BibliographicArticle {source_sha256: $sha})
        RETURN a LIMIT 1
        """
        return self._scalar(q, sha=source_sha256)

    def exists_with_doi_norm(self, doi_norm: str, *, saber_id: Optional[str] = None) -> bool:
        if saber_id is not None:
            q = """
            MATCH (a:BibliographicArticle {doi_norm: $doi, saberId: $saber_id})
            RETURN a LIMIT 1
            """
            return self._scalar(q, doi=doi_norm, saber_id=saber_id)
        q = """
        MATCH (a:BibliographicArticle {doi_norm: $doi})
        RETURN a LIMIT 1
        """
        return self._scalar(q, doi=doi_norm)

    def exists_with_external_id(self, external_id: str, *, saber_id: Optional[str] = None) -> bool:
        if saber_id is not None:
            q = """
            MATCH (a:BibliographicArticle {external_id: $eid, saberId: $saber_id})
            RETURN a LIMIT 1
            """
            return self._scalar(q, eid=external_id, saber_id=saber_id)
        q = """
        MATCH (a:BibliographicArticle {external_id: $eid})
        RETURN a LIMIT 1
        """
        return self._scalar(q, eid=external_id)

    def list_abstract_embedding_rows(
        self, limit: int = 256, *, saber_id: Optional[str] = None
    ) -> List[Tuple[str, List[float]]]:
        scope = "AND a.saberId = $saber_id" if saber_id is not None else ""
        q = f"""
        MATCH (a:BibliographicArticle)
        WHERE a.abstract_embedding IS NOT NULL {scope}
        RETURN a.document_uid AS uid, a.abstract_embedding AS emb
        ORDER BY a.ingested_at DESC
        LIMIT $lim
        """
        params: Dict[str, Any] = {"lim": limit}
        if saber_id is not None:
            params["saber_id"] = saber_id
        driver = self._get_driver()
        with driver.session(database=self.database) as session:
            rows = session.execute_read(lambda tx: list(tx.run(q, **params)))
        out: List[Tuple[str, List[float]]] = []
        for r in rows:
            uid = r.get("uid")
            emb = r.get("emb") or []
            if uid and emb:
                out.append((str(uid), list(emb)))
        return out

    def find_document_sha256(self, logical_name: str, *, saber_id: str) -> Optional[str]:
        q = """
        MATCH (a:BibliographicArticle {saberId: $saber_id, canonical_filename: $name})
        RETURN a.source_sha256 AS sha
        ORDER BY a.ingested_at DESC
        LIMIT 1
        """
        driver = self._get_driver()
        try:
            with driver.session(database=self.database) as session:
                rows = session.execute_read(
                    lambda tx: list(tx.run(q, saber_id=saber_id, name=logical_name))
                )
        except ClientError as e:
            logger.warning("Catalog query warning (label may be missing): %s", e)
            return None
        return rows[0].get("sha") if rows else None

    def merge_article(self, row: BibliographicArticleRecord) -> None:
        q = """
        MERGE (a:BibliographicArticle {document_uid: $document_uid})
        SET a.doi_norm = $doi_norm,
            a.external_id = $external_id,
            a.title = $title,
            a.abstract_text = $abstract_text,
            a.abstract_embedding = $abstract_embedding,
            a.embedding_model = $embedding_model,
            a.canonical_filename = $canonical_filename,
            a.source_sha256 = $source_sha256,
            a.source_size_bytes = $source_size_bytes,
            a.embedded_file_metadata_snapshot = $embedded_snapshot,
            a.ingested_at = coalesce($ingested_at, timestamp())
        """
        scoped: Dict[str, Any] = {}
        if row.saber_id is not None:
            q += " SET a.saberId = $saber_id, a.logical_name = $logical_name "
            scoped["saber_id"] = row.saber_id
            scoped["logical_name"] = row.logical_name
        if row.properties:
            q += " SET a += $props "
            scoped["props"] = dict(row.properties)
        driver = self._get_driver()
        try:
            with driver.session(database=self.database) as session:
                session.execute_write(
                    lambda tx: tx.run(
                        q,
                        document_uid=row.document_uid,
                        doi_norm=row.doi_norm,
                        external_id=row.external_id,
                        title=row.title,
                        abstract_text=row.abstract_text,
                        abstract_embedding=row.abstract_embedding or None,
                        embedding_model=row.embedding_model,
                        canonical_filename=row.canonical_filename,
                        source_sha256=row.source_sha256,
                        source_size_bytes=row.source_size_bytes,
                        embedded_snapshot=row.embedded_file_metadata_snapshot,
                        ingested_at=row.ingested_at,
                        **scoped,
                    )
                )
        except ClientError as e:
            logger.error("merge_article failed: %s", e, exc_info=True)
            raise

    def try_claim_ingest(self, claim_key: str, holder_id: str) -> bool:
        """Acquire ingest claim; returns False if another holder owns ``claim_key``.

        Un claim de más de ``CLAIM_STALE_MS`` se da por abandonado (proceso interrumpido, o
        versiones hasta la 0.2.1, que no los soltaban) y pasa a ``holder_id``.
        """

        def work(tx):
            # MERGE y SET toman el lock antes de leer quién tiene el claim.
            row = tx.run(
                """
                MERGE (l:IngestClaim {claim_key: $ck})
                SET l.claim_key = $ck
                WITH l LIMIT 1
                RETURN l.holder AS holder,
                       coalesce(l.updatedAt, 0) < timestamp() - $stale AS stale
                """,
                ck=claim_key,
                stale=CLAIM_STALE_MS,
            ).single()
            if row["holder"] not in (None, holder_id) and not row["stale"]:
                return False
            tx.run(
                """
                MATCH (l:IngestClaim {claim_key: $ck})
                SET l.holder = $holder, l.updatedAt = timestamp()
                """,
                ck=claim_key,
                holder=holder_id,
            ).consume()
            return True

        self._ensure_claims_unique()
        with self._get_driver().session(database=self.database) as session:
            return bool(session.execute_write(work))

    def _ensure_claims_unique(self) -> None:
        """Sin la restricción, dos MERGE simultáneos crean dos claims y ganan los dos."""
        with self._claims_lock:
            if self._claims_ready:
                return
            try:
                with self._get_driver().session(database=self.database) as session:
                    session.execute_write(
                        lambda tx: tx.run(
                            """
                            MATCH (l:IngestClaim)
                            WITH l ORDER BY coalesce(l.updatedAt, 0) DESC
                            WITH l.claim_key AS key, collect(l) AS claims
                            WHERE key IS NOT NULL
                            UNWIND claims[1..] AS repeated
                            DELETE repeated
                            """
                        ).consume()
                    )
                    session.run(
                        "CREATE CONSTRAINT IF NOT EXISTS FOR (l:IngestClaim) "
                        "REQUIRE l.claim_key IS UNIQUE"
                    ).consume()
            except Neo4jError as exc:  # p. ej. un usuario sin permisos de esquema
                logger.warning(
                    "Could not create the IngestClaim constraint; concurrent ingests of the "
                    "same DOI may not be detected: %s",
                    exc,
                )
            self._claims_ready = True

    def release_claim(self, claim_key: str, holder_id: str) -> None:
        with self._get_driver().session(database=self.database) as session:
            session.execute_write(
                lambda tx: tx.run(
                    "MATCH (l:IngestClaim {claim_key: $ck, holder: $holder}) DELETE l",
                    ck=claim_key,
                    holder=holder_id,
                ).consume()
            )

    def _scalar(self, q: str, **params) -> bool:
        driver = self._get_driver()
        try:
            with driver.session(database=self.database) as session:
                recs = session.execute_read(lambda tx: list(tx.run(q, **params)))
            return bool(recs)
        except ClientError as e:
            logger.warning("Catalog query warning (label may be missing): %s", e)
            return False

    def close(self) -> None:
        if self._driver:
            self._driver.close()
            self._driver = None
