"""
Sesión de ingesta reutilizable y helpers de identidad para la API pública.

``bulk_ingest_documents`` construye (y cierra) un caso de uso por llamada: carga el
modelo de embeddings cada vez. ``IngestSession`` lo construye una sola vez, de forma
perezosa en la primera ingesta, y lo reusa en llamadas sucesivas::

    with ungraph.IngestSession(inference_mode="none") as session:
        session.ingest([DocumentSpec(p, logical_name=rel) for p, rel in files],
                       saber_id="saber-42", properties={"projectId": "p1"})
        session.list_saber_documents("saber-42")    # {logical_name: sha256}
        session.delete_saber("saber-42", documents=["docs/old.md"])
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from ungraph.core.configuration import Settings, get_settings
from ungraph.domain.value_objects.document_identity import (
    DocumentIdentity,
    DocumentSpec,
    validate_graph_properties,
)

logger = logging.getLogger(__name__)

DocumentInput = Union[str, Path, DocumentSpec]
BulkOutcome = Tuple[str, str, Optional[str]]


def build_bulk_inputs(
    documents: Sequence[DocumentInput],
    *,
    saber_id: Optional[str] = None,
    properties: Optional[Mapping[str, Any]] = None,
) -> Tuple[List[Path], Dict[Path, Dict[str, Any]]]:
    """Normaliza rutas / ``DocumentSpec`` en ``(paths, per_file_kwargs)`` del caso de uso bulk.

    Sin ``DocumentSpec``, ``saber_id`` ni ``properties`` devuelve ``per_file_kwargs`` vacío
    (exactamente la llamada de 0.1.6).
    """
    default_props = validate_graph_properties(properties)
    paths: List[Path] = []
    per_file: Dict[Path, Dict[str, Any]] = {}
    for item in documents:
        if isinstance(item, DocumentSpec):
            path = Path(item.path)
            identity = item.identity(default_saber_id=saber_id, default_properties=default_props)
        else:
            path = Path(item)
            identity = DocumentIdentity(saber_id=saber_id, properties=default_props)
        if path in per_file or path in paths:
            raise ValueError(f"Document path given twice: {path}")
        paths.append(path)
        if not identity.is_empty:
            per_file[path] = {"document_identity": identity}
    return paths, per_file


class IngestSession:
    """Caso de uso de ingesta masiva construido una vez (modelo de embeddings cargado una vez).

    Args:
        database: Base Neo4j (default: settings).
        embedding_model: Modelo de embeddings (default: settings).
        inference_mode: ``"none"`` apaga la fase Inference; ``None`` usa settings.
        inference_language: ``"en"`` / ``"es"``.
        embedding_offline: ``"auto"`` (default de la sesión: usa la caché local de
            Hugging Face sin red y solo descarga si falta), ``"always"``, ``"never"`` o
            ``None`` para usar ``settings.embedding_offline``.
        settings: Settings explícitos (default: ``get_settings()``).
    """

    def __init__(
        self,
        *,
        database: Optional[str] = None,
        embedding_model: Optional[str] = None,
        inference_mode: Optional[str] = None,
        inference_language: str = "en",
        embedding_offline: Optional[str] = "auto",
        settings: Optional[Settings] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self.database = database or self._settings.neo4j_database
        self.embedding_model = embedding_model or self._settings.embedding_model
        self.inference_mode = inference_mode
        self.inference_language = inference_language
        self.embedding_offline = embedding_offline
        self._bulk: Any = None
        self._saber_repo: Any = None
        self._closed = False

    # ------------------------------------------------------------------ ciclo de vida
    def __enter__(self) -> "IngestSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("IngestSession is closed")

    @property
    def bulk_use_case(self) -> Any:
        """``BulkIngestDocumentsUseCase`` de la sesión (se crea en el primer uso)."""
        self._check_open()
        if self._bulk is None:
            from ungraph.application.dependencies import create_bulk_ingest_documents_use_case

            kw: Dict[str, Any] = {}
            if self.inference_mode is not None:
                kw["inference_mode"] = self.inference_mode
            if self.embedding_offline is not None:
                kw["embedding_offline"] = self.embedding_offline
            self._bulk = create_bulk_ingest_documents_use_case(
                settings=self._settings,
                database=self.database,
                embedding_model=self.embedding_model,
                inference_language=self.inference_language,
                **kw,
            )
        return self._bulk

    def _saber_repository(self) -> Any:
        self._check_open()
        if self._bulk is not None and getattr(self._bulk, "saber_repository", None) is not None:
            return self._bulk.saber_repository
        if self._saber_repo is None:
            from ungraph.application.dependencies import create_saber_repository

            self._saber_repo = create_saber_repository(database=self.database)
        return self._saber_repo

    def close(self) -> None:
        if self._bulk is not None:
            self._bulk.close()
        if self._saber_repo is not None and hasattr(self._saber_repo, "close"):
            self._saber_repo.close()
        self._bulk = None
        self._saber_repo = None
        self._closed = True

    # ------------------------------------------------------------------ operaciones
    def ingest(
        self,
        documents: Sequence[DocumentInput],
        *,
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
        clean_text: bool = True,
        saber_id: Optional[str] = None,
        properties: Optional[Mapping[str, Any]] = None,
    ) -> List[BulkOutcome]:
        """Ingiere ``documents`` (rutas o ``DocumentSpec``). Ver ``bulk_ingest_documents``."""
        paths, per_file = build_bulk_inputs(documents, saber_id=saber_id, properties=properties)
        if not paths:
            return []
        kw: Dict[str, Any] = {}
        if per_file:
            kw["per_file_kwargs"] = per_file
        outcomes = self.bulk_use_case.execute(
            paths,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            clean_text=clean_text,
            **kw,
        )
        return [(str(p), status, detail) for p, status, detail in outcomes]

    def list_saber_documents(self, saber_id: str) -> Dict[str, Optional[str]]:
        """``{logical_name: sha256}`` de lo catalogado en el saber."""
        return self._saber_repository().list_documents(saber_id)

    def delete_saber(
        self, saber_id: str, documents: Optional[Sequence[str]] = None
    ) -> Dict[str, int]:
        """Borra el saber (o solo ``documents``, por nombre lógico). Devuelve conteos."""
        return self._saber_repository().delete_saber(saber_id, documents=documents)
