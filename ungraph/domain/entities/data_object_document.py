"""
Entidad de Dominio: DataObjectDocument (contrato "Data Object Document")

Representación estructurada y **agnóstica del extractor** de un documento ya
procesado (pre-grafo). Es la estructura de datos reutilizable que permite
organizar, re-chunkear y experimentar SIN reprocesar el original.

Clean Architecture:
- SOLO datos + lógica de acceso/serialización (sin frameworks: nada de Docling,
  LangChain ni Neo4j aquí).
- Un *adapter* de infraestructura (p.ej. ``DoclingDataObjectAdapter``) construye
  este contrato desde un extractor concreto. El único punto que nombra al proveedor
  es ``Extractor.name``.

Uso típico:
    dod = adapter.build(pdf_path)          # infra: Docling -> DataObjectDocument
    dod.save_json(staging / "data_object.json")
    dod2 = DataObjectDocument.load_json(...)   # reutilizar sin reprocesar
    text = dod2.canonical_text()               # spans anclan por char_start/end
    for page, blocks in dod2.blocks_by_page().items(): ...
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = "data_object/v1"
_BLOCK_SEP = "\n\n"


class BlockKind(str, Enum):
    """Tipo semántico de un bloque de contenido (para filtrar/chunkear)."""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    CAPTION = "caption"
    TABLE = "table"
    FORMULA = "formula"
    FOOTNOTE = "footnote"
    REFERENCE = "reference"
    OTHER = "other"


@dataclass
class Source:
    """Provenance del original (agnóstico)."""

    uri: str
    media_type: str = ""          # pdf | html | md | docx ...
    sha256: str = ""
    size_bytes: int = 0


@dataclass
class Extractor:
    """Qué produjo el Data Object. Único campo acoplado al proveedor concreto."""

    name: str                      # p.ej. "docling"
    version: str = ""
    params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Page:
    """Página física (dimensiones opcionales para normalizar bbox)."""

    number: int
    width: Optional[float] = None
    height: Optional[float] = None


@dataclass
class Block:
    """
    Unidad de contenido en orden de lectura (párrafo/heading/lista/caption/...).

    ``char_start``/``char_end`` son offsets dentro de ``canonical_text()`` y habilitan
    anclaje de ``answer_span`` para el gold. ``section_path`` es el breadcrumb de
    secciones (p.ej. ``["3 Methods", "3.1 Coresets"]``) para chunking por sección.
    """

    id: str
    kind: BlockKind
    text: str
    page: int
    order: int
    section_path: List[str] = field(default_factory=list)
    level: Optional[int] = None
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    bbox: Optional[List[float]] = None   # [x0, y0, x1, y1] en coords de página


@dataclass
class Table:
    """Tabla estructurada (opcional)."""

    id: str
    page: int
    section_path: List[str] = field(default_factory=list)
    n_rows: int = 0
    n_cols: int = 0
    markdown: str = ""


@dataclass
class DataObjectDocument:
    """Contrato raíz. Agnóstico del extractor; serializable a JSON para staging."""

    doc_id: str
    source: Source
    extractor: Extractor
    n_pages: int
    pages: List[Page] = field(default_factory=list)
    blocks: List[Block] = field(default_factory=list)
    tables: List[Table] = field(default_factory=list)
    title: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    language: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    schema_version: str = SCHEMA_VERSION

    # --- acceso / re-chunking ---
    def ordered_blocks(self) -> List[Block]:
        """Bloques en orden de lectura global."""
        return sorted(self.blocks, key=lambda b: b.order)

    def _assemble(self) -> Tuple[str, List[Tuple[int, int]]]:
        """Concatena bloques en orden y devuelve (texto, offsets alineados)."""
        parts: List[str] = []
        offsets: List[Tuple[int, int]] = []
        pos = 0
        for i, b in enumerate(self.ordered_blocks()):
            if i > 0:
                pos += len(_BLOCK_SEP)
            start = pos
            parts.append(b.text)
            pos += len(b.text)
            offsets.append((start, pos))
        return (_BLOCK_SEP.join(parts), offsets)

    def canonical_text(self) -> str:
        """Texto canónico (bloques en orden). Base para ``char_start/end``."""
        return self._assemble()[0]

    def recompute_offsets(self) -> "DataObjectDocument":
        """Asigna ``char_start/char_end`` consistentes con ``canonical_text()``."""
        ordered = self.ordered_blocks()
        _, offsets = self._assemble()
        for b, (s, e) in zip(ordered, offsets):
            b.char_start, b.char_end = s, e
        return self

    def blocks_by_page(self) -> Dict[int, List[Block]]:
        out: Dict[int, List[Block]] = {}
        for b in self.ordered_blocks():
            out.setdefault(b.page, []).append(b)
        return out

    def blocks_by_section(self) -> Dict[Tuple[str, ...], List[Block]]:
        out: Dict[Tuple[str, ...], List[Block]] = {}
        for b in self.ordered_blocks():
            out.setdefault(tuple(b.section_path), []).append(b)
        return out

    # --- serialización ---
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["blocks"] = [{**asdict(b), "kind": b.kind.value} for b in self.blocks]
        return d

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def save_json(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json(), encoding="utf-8")
        return path

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DataObjectDocument":
        return cls(
            doc_id=str(data["doc_id"]),
            source=Source(**(data.get("source") or {"uri": ""})),
            extractor=Extractor(**(data.get("extractor") or {"name": "unknown"})),
            n_pages=int(data.get("n_pages") or 0),
            pages=[Page(**p) for p in (data.get("pages") or [])],
            blocks=[
                Block(
                    id=str(b["id"]),
                    kind=BlockKind(str(b.get("kind") or "other")),
                    text=str(b.get("text") or ""),
                    page=int(b.get("page") or 0),
                    order=int(b.get("order") or 0),
                    section_path=list(b.get("section_path") or []),
                    level=b.get("level"),
                    char_start=b.get("char_start"),
                    char_end=b.get("char_end"),
                    bbox=b.get("bbox"),
                )
                for b in (data.get("blocks") or [])
            ],
            tables=[Table(**t) for t in (data.get("tables") or [])],
            title=data.get("title"),
            authors=list(data.get("authors") or []),
            language=data.get("language"),
            metadata=dict(data.get("metadata") or {}),
            created_at=str(data.get("created_at") or ""),
            schema_version=str(data.get("schema_version") or SCHEMA_VERSION),
        )

    @classmethod
    def from_json(cls, text: str) -> "DataObjectDocument":
        return cls.from_dict(json.loads(text))

    @classmethod
    def load_json(cls, path: Path) -> "DataObjectDocument":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))
