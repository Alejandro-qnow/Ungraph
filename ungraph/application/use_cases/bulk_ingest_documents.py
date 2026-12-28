"""
Bulk document ingestion with bounded concurrency, duplicate guard and catalog merge.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ungraph.application.use_cases.ingest_document import IngestDocumentUseCase
from ungraph.core.configuration import Settings, get_settings
from ungraph.domain.repositories.catalog_repository import (
    BibliographicArticleRecord,
    CatalogRepository,
)
from ungraph.domain.repositories.saber_repository import SaberRepository
from ungraph.domain.services.duplicate_guard_service import DuplicateGuardService
from ungraph.domain.value_objects.deduplication import normalize_doi
from ungraph.domain.value_objects.document_identity import DocumentIdentity, saber_claim_key

logger = logging.getLogger(__name__)


class BulkIngestDocumentsUseCase:
    """
    ``worker`` = un archivo: duplicate_guard → ingest → catálogo.

    Identidad por documento: ``per_file_kwargs[path]["document_identity"]`` (un
    :class:`DocumentIdentity`). Con ``saber_id`` el guard de duplicados mira solo ese
    saber y, si el mismo documento lógico cambió, tras ingerir la versión nueva se poda
    la anterior con ``saber_repository`` (si no hay, se avisa y la anterior queda).
    """

    def __init__(
        self,
        ingest_document_use_case: IngestDocumentUseCase,
        duplicate_guard: DuplicateGuardService,
        catalog_repository: CatalogRepository,
        *,
        settings: Optional[Settings] = None,
        saber_repository: Optional[SaberRepository] = None,
    ):
        self._ingest = ingest_document_use_case
        self._guard = duplicate_guard
        self._catalog = catalog_repository
        self._settings = settings or get_settings()
        self.saber_repository = saber_repository

    def execute(
        self,
        paths: List[Path],
        *,
        per_file_kwargs: Optional[Dict[Path, Dict[str, Any]]] = None,
        use_tqdm_progress: bool = False,
        **execute_kwargs: Any,
    ) -> List[Tuple[Path, str, Optional[str]]]:
        """
        Returns list of tuples ``(path, status, detail)`` where status is ``ok`` | ``skipped`` | ``error``.
        """
        per_file_kwargs = per_file_kwargs or {}
        holder_base = uuid.uuid4().hex[:12]
        max_workers = getattr(self._settings, "ingest_max_workers", 4)

        def _run_claimed(ix: int, file_path: Path) -> Tuple[Path, str, Optional[str]]:
            """Reserva el DOI solo mientras se ingiere; después, los duplicados los ve el catálogo."""
            meta = per_file_kwargs.get(file_path, {})
            claim_key = normalize_doi(meta.get("doi"))
            if not claim_key:
                return _run_one(file_path)
            identity: Optional[DocumentIdentity] = meta.get("document_identity")
            if identity is not None and identity.saber_id is not None:
                claim_key = saber_claim_key(identity.saber_id, claim_key)
            holder = f"bulk-{holder_base}-{ix}"
            if not self._catalog.try_claim_ingest(claim_key, holder):
                return (file_path, "skipped", "claim_not_acquired_same_doi")
            try:
                return _run_one(file_path)
            finally:
                try:
                    self._catalog.release_claim(claim_key, holder)
                except Exception as exc:  # el documento ya está resuelto; el claim caduca
                    logger.warning("Could not release ingest claim %s: %s", claim_key, exc)

        def _run_one(file_path: Path) -> Tuple[Path, str, Optional[str]]:
            meta = dict(per_file_kwargs.get(file_path, {}))
            doi = meta.pop("doi", None)
            external_id = meta.pop("external_id", None)
            abstract_text = meta.pop("abstract_text", None)
            embedded_meta = meta.pop("embedded_metadata", None)
            title_catalog = meta.pop("title", None)
            identity: Optional[DocumentIdentity] = meta.pop("document_identity", None)
            if identity is not None and identity.is_empty:
                identity = None
            saber_id = identity.saber_id if identity is not None else None
            logical_name = identity.name_for(file_path) if identity is not None else None
            n_doi = normalize_doi(doi)
            guard_kw: Dict[str, Any] = {}
            if saber_id is not None:
                # Solo se pasa con ámbito: guards de terceros siguen funcionando sin él.
                guard_kw = {"saber_id": saber_id, "logical_name": logical_name}
            chk = self._guard.evaluate(
                file_path,
                doi=n_doi or doi,
                external_id=external_id,
                abstract_text=abstract_text,
                embedded_metadata=embedded_meta,
                **guard_kw,
            )
            if chk.should_skip_ingest:
                return (file_path, "skipped", chk.reason)
            if identity is not None:
                meta["document_identity"] = identity

            uid = meta.pop("source_document_uid", None) or str(uuid.uuid4())
            try:
                chunks = self._ingest.execute(
                    file_path,
                    source_document_uid=uid,
                    doi=n_doi or doi,
                    external_id=str(external_id) if external_id is not None else None,
                    abstract_text=abstract_text,
                    embedded_file_metadata_snapshot=embedded_meta,
                    persist_catalog_snapshot=False,
                    **execute_kwargs,
                    **meta,
                )
                digest = chk.source_sha256
                snapshot = (
                    json.dumps(embedded_meta, sort_keys=True, ensure_ascii=False, default=str)
                    if embedded_meta
                    else None
                )
                abs_emb = None
                embed_model = None
                if abstract_text and self._ingest.embedding_service is not None:
                    try:
                        vo = self._ingest.embedding_service.generate_embedding(abstract_text)
                        abs_emb = vo.vector
                        embed_model = vo.encoder_info
                    except Exception as ex_emb:
                        logger.debug("Bulk catalog abstract_embedding skipped: %s", ex_emb)

                stat = Path(file_path).stat()
                row = BibliographicArticleRecord(
                    document_uid=uid,
                    doi_norm=n_doi,
                    external_id=str(external_id) if external_id is not None else None,
                    title=title_catalog,
                    abstract_text=abstract_text,
                    abstract_embedding=abs_emb,
                    embedding_model=embed_model,
                    canonical_filename=logical_name or file_path.name,
                    source_sha256=digest,
                    source_size_bytes=stat.st_size,
                    embedded_file_metadata_snapshot=snapshot,
                    ingested_at=None,
                    saber_id=saber_id,
                    logical_name=identity.logical_name if identity is not None else None,
                    properties=dict(identity.properties) if identity is not None else None,
                )
                self._catalog.merge_article(row)
                if getattr(chk, "replaces_previous_version", False) and saber_id is not None:
                    self._prune_previous(saber_id, logical_name or file_path.name, uid)
                logger.info(
                    "Bulk ingest ok %s chunks=%s doc_uid=%s", file_path, len(chunks), uid
                )
                return (file_path, "ok", uid)
            except Exception as exc:
                logger.exception("Bulk ingest failed for %s: %s", file_path, exc)
                return (file_path, "error", str(exc))

        outcomes: List[Tuple[Path, str, Optional[str]]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {pool.submit(_run_claimed, i, p): p for i, p in enumerate(paths)}
            iterator: Any = concurrent.futures.as_completed(futs)
            if use_tqdm_progress:
                try:
                    from tqdm import tqdm

                    iterator = tqdm(
                        iterator,
                        total=len(futs),
                        desc="Ingesta masiva",
                        unit="archivo",
                    )
                except ImportError:
                    pass
            for fut in iterator:
                outcomes.append(fut.result())
        return outcomes

    def _prune_previous(self, saber_id: str, logical_name: str, keep_uid: str) -> None:
        if self.saber_repository is None:
            logger.warning(
                "Document %s changed in saber %s but no saber_repository is configured; "
                "the previous version stays in the graph",
                logical_name,
                saber_id,
            )
            return
        counts = self.saber_repository.prune_previous_versions(saber_id, logical_name, keep_uid)
        logger.info("Pruned previous version of %s in saber %s: %s", logical_name, saber_id, counts)

    def close(self) -> None:
        """Cierra driver/sesiones del repositorio de ingesta subyacente."""
        ing = self._ingest
        if hasattr(ing.chunk_repository, "close"):
            ing.chunk_repository.close()
        if hasattr(ing.index_service, "close"):
            ing.index_service.close()
        for extra in (self._catalog, getattr(ing, "catalog_repository", None), self.saber_repository):
            if extra is not None and hasattr(extra, "close"):
                try:
                    extra.close()
                except Exception as exc:  # pragma: no cover - cierre best-effort
                    logger.debug("close() failed on %s: %s", type(extra).__name__, exc)
