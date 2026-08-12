"""
Re-chunker desde ``DataObjectDocument`` (pre-grafo estructurado).

Permite experimentar con distintas granularidades de chunk SIN reprocesar el
original: por página, por sección, por bloque o por ventana (agregando bloques).
Cada chunk conserva ``page`` real, ``section_path`` y offsets de carácter en el
``canonical_text()`` — habilitando topología File→Page→Chunk correcta y anclaje de
``answer_span`` para el gold.

Puro: solo consume el contrato de dominio; sin frameworks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Tuple

from ungraph.domain.entities.data_object_document import (
    Block,
    BlockKind,
    DataObjectDocument,
)

RechunkStrategy = str  # "page" | "section" | "block" | "window"

# Por defecto excluimos referencias/pies (ruido para NER/retrieval).
DEFAULT_EXCLUDE = (BlockKind.REFERENCE, BlockKind.FOOTNOTE)


@dataclass
class RechunkedChunk:
    """Chunk derivado del Data Object, con provenance estructural."""

    text: str
    order: int
    page_start: int
    page_end: int
    section_path: List[str]
    char_start: int
    char_end: int
    doc_id: str
    strategy: str
    n_blocks: int = 1
    metadata: Dict[str, object] = field(default_factory=dict)


def _filter_blocks(
    dod: DataObjectDocument, exclude: Sequence[BlockKind]
) -> List[Block]:
    ex = set(exclude or ())
    return [b for b in dod.ordered_blocks() if b.kind not in ex and (b.text or "").strip()]


def _emit(
    group: List[Block], *, doc_id: str, strategy: str, order: int
) -> RechunkedChunk:
    text = "\n\n".join(b.text for b in group)
    pages = [b.page for b in group if b.page]
    starts = [b.char_start for b in group if b.char_start is not None]
    ends = [b.char_end for b in group if b.char_end is not None]
    return RechunkedChunk(
        text=text,
        order=order,
        page_start=min(pages) if pages else 0,
        page_end=max(pages) if pages else 0,
        section_path=list(group[0].section_path) if group else [],
        char_start=min(starts) if starts else 0,
        char_end=max(ends) if ends else 0,
        doc_id=doc_id,
        strategy=strategy,
        n_blocks=len(group),
    )


def rechunk(
    dod: DataObjectDocument,
    *,
    strategy: RechunkStrategy = "window",
    chunk_size: int = 1000,
    chunk_overlap: int = 200,
    exclude_kinds: Sequence[BlockKind] = DEFAULT_EXCLUDE,
) -> List[RechunkedChunk]:
    """Devuelve chunks según ``strategy``.

    - ``page``: un chunk por página.
    - ``section``: un chunk por ``section_path`` (breadcrumb completo).
    - ``block``: un chunk por bloque.
    - ``window``: agrega bloques hasta ~``chunk_size`` chars con solape por bloques.
    """
    blocks = _filter_blocks(dod, exclude_kinds)
    if not blocks:
        return []

    if strategy == "block":
        return [
            _emit([b], doc_id=dod.doc_id, strategy=strategy, order=i)
            for i, b in enumerate(blocks)
        ]

    if strategy == "page":
        groups: Dict[int, List[Block]] = {}
        for b in blocks:
            groups.setdefault(b.page, []).append(b)
        return [
            _emit(groups[p], doc_id=dod.doc_id, strategy=strategy, order=i)
            for i, p in enumerate(sorted(groups))
        ]

    if strategy == "section":
        out: List[RechunkedChunk] = []
        cur_key: Tuple[str, ...] = None  # type: ignore[assignment]
        cur: List[Block] = []
        order = 0
        for b in blocks:
            key = tuple(b.section_path)
            if cur and key != cur_key:
                out.append(_emit(cur, doc_id=dod.doc_id, strategy=strategy, order=order))
                order += 1
                cur = []
            cur_key = key
            cur.append(b)
        if cur:
            out.append(_emit(cur, doc_id=dod.doc_id, strategy=strategy, order=order))
        return out

    # window: agrega bloques hasta chunk_size; solape re-incluye bloques finales
    if strategy == "window":
        out = []
        i = 0
        order = 0
        n = len(blocks)
        while i < n:
            group: List[Block] = []
            length = 0
            j = i
            while j < n and (not group or length + len(blocks[j].text) <= chunk_size):
                group.append(blocks[j])
                length += len(blocks[j].text) + 2
                j += 1
            out.append(_emit(group, doc_id=dod.doc_id, strategy="window", order=order))
            order += 1
            if j >= n:
                break
            # solape: retroceder bloques cuya suma ~ chunk_overlap
            back = 0
            k = j - 1
            while k > i and back < chunk_overlap:
                back += len(blocks[k].text)
                k -= 1
            i = max(k + 1, i + 1)
        return out

    raise ValueError(f"strategy desconocida: {strategy!r}")
