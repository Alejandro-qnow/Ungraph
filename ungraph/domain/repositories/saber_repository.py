"""Interfaz: operaciones por saber (ámbito de documentos ingeridos con ``saber_id``)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, Optional, Sequence


class SaberRepository(ABC):
    """Listar y borrar lo que un saber creó en el grafo."""

    @abstractmethod
    def list_documents(self, saber_id: str) -> Dict[str, Optional[str]]:
        """``{logical_name: source_sha256}`` de los documentos catalogados en el saber."""

    @abstractmethod
    def delete_saber(
        self,
        saber_id: str,
        documents: Optional[Sequence[str]] = None,
    ) -> Dict[str, int]:
        """Borra el saber entero o solo ``documents`` (nombres lógicos) dentro de él.

        Devuelve conteos por tipo de nodo/relación borrado.
        """

    def delete_documents(self, filenames: Sequence[str]) -> Dict[str, int]:
        """Borra documentos ingeridos **sin** saber, por el nombre con que se guardaron.

        No es abstracto para no romper implementaciones de terceros.
        """
        raise NotImplementedError(f"{type(self).__name__} does not support delete_documents")

    @abstractmethod
    def prune_previous_versions(
        self,
        saber_id: str,
        logical_name: str,
        keep_document_uid: str,
    ) -> Dict[str, int]:
        """Borra las versiones de ``logical_name`` distintas de ``keep_document_uid``."""
