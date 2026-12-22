"""
Identidad lógica de un documento ingerido y su "saber" (ámbito de pertenencia).

Hasta 0.1.6 un ``File`` se identificaba solo por el nombre físico del archivo
(``MERGE (f:File {filename})``) y el catálogo de duplicados era global: dos ``README.md``
de repositorios distintos se fundían en el mismo ``File``/``Page`` y el segundo se
saltaba como duplicado.

``DocumentIdentity`` permite al llamador decir *qué* documento es (``logical_name``, p. ej.
``docs/README.md``), *de quién* es (``saber_id``, el conjunto que se ingiere y se borra
junto) y qué propiedades extra deben quedar en ``File``/``Page``/``Chunk`` y en el catálogo
(``properties``, p. ej. ``{"projectId": "p1", "relPath": "docs/README.md"}``).

Sin identidad, todo funciona exactamente como antes (compatibilidad hacia atrás).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

#: Propiedad del grafo que lleva el saber en File, Page, Chunk, BibliographicArticle.
SABER_ID_PROPERTY = "saberId"

#: Claves de ``Chunk.metadata`` con las que el caso de uso pasa el ámbito al repositorio.
META_SABER_ID = "saber_id"
META_GRAPH_PROPERTIES = "graph_properties"
META_LOGICAL_NAME = "logical_name"

#: Separador de las claves de ``IngestClaim`` limitadas a un saber.
SABER_CLAIM_SEPARATOR = "::"


def saber_claim_key(saber_id: str, key: str) -> str:
    """Clave de ``IngestClaim`` (lock por DOI) dentro de un saber."""
    return f"{saber_id}{SABER_CLAIM_SEPARATOR}{key}"


_SAFE_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

#: Propiedades que ungraph escribe y que ``properties`` no puede pisar.
RESERVED_PROPERTIES = frozenset(
    {
        SABER_ID_PROPERTY,
        "filename",
        "page_number",
        "chunk_id",
        "chunk_id_consecutive",
        "page_content",
        "embeddings",
        "embeddings_dimensions",
        "embedding_encoder_info",
        "is_unitary",
        "source_document_uid",
        "source_parent_uids",
        "doi_norm",
        "primary_parent_uid",
        "createdAt",
        "document_uid",
        "logical_name",
        "canonical_filename",
        "source_sha256",
    }
)

_SCALARS = (str, int, float, bool)


def _validate_value(key: str, value: Any) -> Any:
    if value is None or isinstance(value, _SCALARS):
        return value
    if isinstance(value, (list, tuple)):
        items = list(value)
        if all(isinstance(v, _SCALARS) for v in items):
            return items
    raise ValueError(
        f"Property {key!r} must be a scalar (str/int/float/bool) or a list of scalars; "
        f"got {type(value).__name__}"
    )


def validate_graph_properties(properties: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Valida claves (identificadores Neo4j simples, no reservados) y valores (escalares)."""
    if not properties:
        return {}
    out: Dict[str, Any] = {}
    for key, value in properties.items():
        if not isinstance(key, str) or not _SAFE_KEY.match(key):
            raise ValueError(
                f"Invalid property name {key!r}: use letters, digits and '_' (max 64), "
                "not starting with a digit"
            )
        if key in RESERVED_PROPERTIES:
            raise ValueError(f"Property {key!r} is reserved by ungraph")
        out[key] = _validate_value(key, value)
    return out


@dataclass(frozen=True)
class DocumentIdentity:
    """Identidad lógica + ámbito de un documento.

    Attributes:
        logical_name: Nombre con el que el documento queda en el grafo (``File.filename``,
            ``Chunk.filename``, ``BibliographicArticle.canonical_filename``). Si es None se
            usa el nombre del archivo físico. Con ``logical_name`` no se guarda la ruta
            absoluta del archivo en ``Chunk.source_parent_uids``.
        saber_id: Ámbito de pertenencia. Si se da, ``File``/``Page`` se identifican por
            ``(filename, saberId)`` y el guard de duplicados mira solo dentro del saber.
        properties: Propiedades extra (escalares) para File, Page, Chunk y catálogo.
    """

    logical_name: Optional[str] = None
    saber_id: Optional[str] = None
    properties: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.logical_name is not None:
            name = str(self.logical_name).strip()
            if not name:
                raise ValueError("logical_name cannot be empty")
            object.__setattr__(self, "logical_name", name)
        if self.saber_id is not None:
            sid = str(self.saber_id).strip()
            if not sid:
                raise ValueError("saber_id cannot be empty")
            object.__setattr__(self, "saber_id", sid)
        object.__setattr__(self, "properties", validate_graph_properties(self.properties))

    @property
    def is_scoped(self) -> bool:
        return self.saber_id is not None

    @property
    def is_empty(self) -> bool:
        return self.logical_name is None and self.saber_id is None and not self.properties

    def name_for(self, file_path: Union[str, Path]) -> str:
        """Nombre que tendrá el documento en el grafo."""
        return self.logical_name or Path(file_path).name


@dataclass(frozen=True)
class DocumentSpec:
    """Un documento a ingerir con su identidad (entrada de ``bulk_ingest_documents``).

    Ejemplo::

        DocumentSpec("/repo/docs/README.md", logical_name="docs/README.md",
                     saber_id="saber-42", properties={"projectId": "p1"})
    """

    path: Union[str, Path]
    logical_name: Optional[str] = None
    saber_id: Optional[str] = None
    properties: Dict[str, Any] = field(default_factory=dict)

    def identity(
        self,
        *,
        default_saber_id: Optional[str] = None,
        default_properties: Optional[Mapping[str, Any]] = None,
    ) -> DocumentIdentity:
        props: Dict[str, Any] = dict(default_properties or {})
        props.update(self.properties or {})
        return DocumentIdentity(
            logical_name=self.logical_name,
            saber_id=self.saber_id if self.saber_id is not None else default_saber_id,
            properties=props,
        )
