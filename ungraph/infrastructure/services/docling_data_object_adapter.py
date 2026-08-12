"""
Adapter de infraestructura: Docling → DataObjectDocument.

Traduce un ``DoclingDocument`` (proveedor concreto) al contrato agnóstico
``DataObjectDocument`` del dominio. Es el ÚNICO lugar acoplado a Docling; para
sumar otro extractor (PyMuPDF, GROBID, Unstructured...) se agrega otro adapter
que produzca el mismo contrato.

- ``build(path)``: corre Docling (lento; una sola vez) y mapea.
- ``from_docling_document(dl, ...)``: mapeo PURO (testeable sin conversión).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ungraph.domain.entities.data_object_document import (
    Block,
    BlockKind,
    DataObjectDocument,
    Extractor,
    Page,
    Source,
    Table,
)

# DocItemLabel.value → BlockKind
_LABEL_TO_KIND = {
    "title": BlockKind.HEADING,
    "section_header": BlockKind.HEADING,
    "text": BlockKind.PARAGRAPH,
    "paragraph": BlockKind.PARAGRAPH,
    "code": BlockKind.PARAGRAPH,
    "list_item": BlockKind.LIST_ITEM,
    "caption": BlockKind.CAPTION,
    "formula": BlockKind.FORMULA,
    "footnote": BlockKind.FOOTNOTE,
    "reference": BlockKind.REFERENCE,
    "table": BlockKind.TABLE,
}
# Labels de layout/ruido que no aportan texto de contenido
_SKIP_LABELS = {
    "page_header",
    "page_footer",
    "picture",
    "chart",
    "form",
    "key_value_region",
    "checkbox_selected",
    "checkbox_unselected",
    "handwritten_text",
    "empty_value",
    "document_index",
    "grading_scale",
}


class DoclingDataObjectAdapter:
    """Construye ``DataObjectDocument`` desde Docling."""

    def __init__(self, converter: Any = None) -> None:
        self._converter = converter

    def build(
        self,
        source_path: Path,
        *,
        doc_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> DataObjectDocument:
        from docling.document_converter import DocumentConverter

        source_path = Path(source_path)
        converter = self._converter or DocumentConverter()
        result = converter.convert(str(source_path))
        version = self._docling_version()
        return self.from_docling_document(
            result.document,
            source_path=source_path,
            doc_id=doc_id,
            metadata=metadata,
            extractor_version=version,
        )

    @staticmethod
    def _docling_version() -> str:
        try:
            from importlib.metadata import version

            return version("docling")
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _bbox(prov: Any) -> Optional[List[float]]:
        try:
            b = prov.bbox
            return [float(b.l), float(b.t), float(b.r), float(b.b)]
        except Exception:  # noqa: BLE001
            return None

    @classmethod
    def from_docling_document(
        cls,
        dl: Any,
        *,
        source_path: Path,
        doc_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        extractor_version: str = "",
    ) -> DataObjectDocument:
        source_path = Path(source_path)
        doc_id = doc_id or source_path.stem

        # --- páginas ---
        pages: List[Page] = []
        try:
            for pno in sorted(dl.pages):
                pg = dl.pages[pno]
                size = getattr(pg, "size", None)
                pages.append(
                    Page(
                        number=int(pno),
                        width=float(getattr(size, "width", None)) if size else None,
                        height=float(getattr(size, "height", None)) if size else None,
                    )
                )
        except Exception:  # noqa: BLE001
            pages = []
        n_pages = len(pages) or int(getattr(dl, "num_pages", 0) or 0)

        # --- bloques (orden de lectura) + jerarquía de secciones ---
        blocks: List[Block] = []
        tables: List[Table] = []
        section_stack: List[tuple] = []  # (level, text)
        order = 0
        for item, _lvl in dl.iterate_items():
            label = getattr(getattr(item, "label", None), "value", None) or str(
                getattr(item, "label", "")
            )
            if label in _SKIP_LABELS:
                continue
            text = (getattr(item, "text", "") or "").strip()
            prov = (getattr(item, "prov", None) or [None])[0]
            page = int(getattr(prov, "page_no", 0) or 0) if prov else 0
            bbox = cls._bbox(prov) if prov else None
            ref = getattr(item, "self_ref", None) or f"item_{order}"

            if label in ("title", "section_header"):
                hlevel = int(getattr(item, "level", 1) or 1)
                if label == "title":
                    hlevel = 0
                section_stack = [(lv, tx) for (lv, tx) in section_stack if lv < hlevel]
                if text:
                    section_stack.append((hlevel, text))
                section_path = [tx for (_lv, tx) in section_stack]
                if not text:
                    continue
                blocks.append(
                    Block(
                        id=str(ref),
                        kind=BlockKind.HEADING,
                        text=text,
                        page=page,
                        order=order,
                        section_path=list(section_path),
                        level=hlevel,
                        bbox=bbox,
                    )
                )
                order += 1
                continue

            section_path = [tx for (_lv, tx) in section_stack]

            if label == "table":
                md = cls._table_markdown(item, dl)
                nrows, ncols = cls._table_shape(item)
                tables.append(
                    Table(
                        id=str(ref),
                        page=page,
                        section_path=list(section_path),
                        n_rows=nrows,
                        n_cols=ncols,
                        markdown=md,
                    )
                )
                if md:
                    blocks.append(
                        Block(
                            id=str(ref),
                            kind=BlockKind.TABLE,
                            text=md,
                            page=page,
                            order=order,
                            section_path=list(section_path),
                            bbox=bbox,
                        )
                    )
                    order += 1
                continue

            if not text:
                continue
            blocks.append(
                Block(
                    id=str(ref),
                    kind=_LABEL_TO_KIND.get(label, BlockKind.OTHER),
                    text=text,
                    page=page,
                    order=order,
                    section_path=list(section_path),
                    bbox=bbox,
                )
            )
            order += 1

        raw = source_path.read_bytes() if source_path.exists() else b""
        source = Source(
            uri=str(source_path),
            media_type=source_path.suffix.lstrip(".").lower(),
            sha256=hashlib.sha256(raw).hexdigest() if raw else "",
            size_bytes=len(raw),
        )
        dod = DataObjectDocument(
            doc_id=doc_id,
            source=source,
            extractor=Extractor(name="docling", version=extractor_version),
            n_pages=n_pages,
            pages=pages,
            blocks=blocks,
            tables=tables,
            title=cls._title(dl),
            metadata=dict(metadata or {}),
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        return dod.recompute_offsets()

    @staticmethod
    def _title(dl: Any) -> Optional[str]:
        try:
            for item, _ in dl.iterate_items():
                if getattr(getattr(item, "label", None), "value", "") == "title":
                    return (getattr(item, "text", "") or "").strip() or None
        except Exception:  # noqa: BLE001
            pass
        return None

    @staticmethod
    def _table_markdown(item: Any, dl: Any) -> str:
        for call in (lambda: item.export_to_markdown(dl), lambda: item.export_to_markdown()):
            try:
                return (call() or "").strip()
            except Exception:  # noqa: BLE001
                continue
        return ""

    @staticmethod
    def _table_shape(item: Any) -> tuple:
        try:
            data = item.data
            return int(getattr(data, "num_rows", 0) or 0), int(getattr(data, "num_cols", 0) or 0)
        except Exception:  # noqa: BLE001
            return 0, 0
