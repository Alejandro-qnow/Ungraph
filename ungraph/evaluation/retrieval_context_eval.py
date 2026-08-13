"""
Thin retrieval-eval layer over :class:`~ungraph.domain.services.search_service.SearchService`.

Install DeepEval for scored metrics: ``pip install 'ungraph[eval]'``.
LLM-based metrics need an API key configured for DeepEval (see its docs).
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ungraph.domain.services.embedding_service import EmbeddingService
from ungraph.domain.services.search_service import SearchResult, SearchService


def search_results_to_contexts(results: List[SearchResult]) -> List[str]:
    """Plain text contexts from search hits (chunk body only)."""
    out: List[str] = []
    for r in results:
        if r.content and str(r.content).strip():
            out.append(str(r.content))
    return out


def retrieve_text_contexts(
    search: SearchService,
    query: str,
    *,
    limit: int = 5,
) -> List[str]:
    return search_results_to_contexts(search.text_search(query, limit=limit))


def retrieve_vector_contexts(
    search: SearchService,
    embedding_service: EmbeddingService,
    query: str,
    *,
    limit: int = 5,
) -> List[str]:
    emb = embedding_service.generate_embedding(query)
    return search_results_to_contexts(search.vector_search(emb, limit=limit))


def retrieve_hybrid_contexts(
    search: SearchService,
    embedding_service: EmbeddingService,
    query: str,
    *,
    limit: int = 5,
    weights: Tuple[float, float] = (0.3, 0.7),
) -> List[str]:
    emb = embedding_service.generate_embedding(query)
    return search_results_to_contexts(
        search.hybrid_search(query, emb, weights=weights, limit=limit)
    )


def _dedupe_keep_order(items: Sequence[str]) -> List[str]:
    seen: set = set()
    out: List[str] = []
    for it in items:
        key = it.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(it)
    return out


def _verbalize_entity(e: Mapping[str, Any]) -> str:
    name = str(e.get("name") or "").strip()
    if not name:
        return ""
    typ = str(e.get("type") or "").strip()
    if typ and typ.upper() != "UNKNOWN":
        return f"{name} ({typ})"
    return name


def _verbalize_relation(r: Mapping[str, Any]) -> str:
    s = str(r.get("subject") or "").strip()
    p = str(r.get("predicate") or r.get("relation_type") or "").strip()
    o = str(r.get("object") or "").strip()
    if not s or not o:
        return ""
    return f"{s} {p} {o}".strip() if p else f"{s} {o}"


def retrieve_graphrag_contexts(
    search: SearchService,
    query: str,
    *,
    top_k: int = 5,
    include_chunk_text: bool = True,
    min_confidence: float = 0.0,
) -> List[str]:
    """
    Contexto **grafo-anclado** por query (Y dependiente del Transform).

    Recupera los top-k chunks relevantes por texto y aumenta cada uno con las
    entidades (Facts MENTIONS con provenance al chunk) y las relaciones tipadas
    entre esas entidades. A diferencia de :func:`retrieve_text_contexts`, el
    contexto expone la estructura extraída por la familia de inferencia, por lo
    que la corrección puede depender del Transform (llm vs ner/pattern).

    ``search`` debe exponer ``text_search`` y, para el bloque de grafo,
    ``fetch_graph_context_for_chunks(chunk_ids, *, min_confidence)`` (ver
    :class:`~ungraph.infrastructure.services.neo4j_search_service.Neo4jSearchService`).
    Si ese método no existe, degrada a solo-texto.

    Args:
        top_k: número de chunks relevantes a recuperar.
        include_chunk_text: incluir el texto del chunk además del bloque de grafo.
            Con ``True`` el baseline solo-texto es un subconjunto → el delta aísla
            el aporte del grafo.
        min_confidence: umbral para filtrar Facts ruidosos (útil para NER).
    """
    hits = search.text_search(query, limit=top_k)
    if not hits:
        return []

    chunk_ids = [h.chunk_id for h in hits if getattr(h, "chunk_id", None)]
    graph: Dict[str, Any] = {}
    fetch = getattr(search, "fetch_graph_context_for_chunks", None)
    if callable(fetch) and chunk_ids:
        graph = fetch(chunk_ids, min_confidence=min_confidence) or {}

    contexts: List[str] = []
    for h in hits:
        parts: List[str] = []
        if include_chunk_text and h.content and str(h.content).strip():
            parts.append(str(h.content).strip())

        g = graph.get(getattr(h, "chunk_id", None)) or {}
        ent_lines = _dedupe_keep_order(
            [_verbalize_entity(e) for e in (g.get("entities") or []) if _verbalize_entity(e)]
        )
        rel_lines = _dedupe_keep_order(
            [_verbalize_relation(r) for r in (g.get("relations") or []) if _verbalize_relation(r)]
        )
        if ent_lines:
            parts.append("[graph entities] " + "; ".join(ent_lines))
        if rel_lines:
            parts.append("[graph relations] " + "; ".join(rel_lines))

        ctx = "\n".join(parts).strip()
        if ctx:
            contexts.append(ctx)
    return contexts


def evaluate_retrieval_with_deepeval(
    *,
    query: str,
    retrieval_contexts: Sequence[str],
    expected_output: Optional[str] = None,
    actual_output: Optional[str] = None,
    include_precision_recall: bool = False,
    relevancy_threshold: float = 0.5,
) -> Dict[str, Any]:
    """
    Run DeepEval contextual metrics on retrieved strings.

    Requires ``deepeval`` (``ungraph[eval]``). Precision/recall need ``expected_output``.
    """
    try:
        from deepeval.metrics import (
            ContextualPrecisionMetric,
            ContextualRecallMetric,
            ContextualRelevancyMetric,
        )
        from deepeval.test_case import LLMTestCase
    except ImportError as e:
        raise ImportError(
            "DeepEval is not installed. Install with: pip install 'ungraph[eval]'"
        ) from e

    tc = LLMTestCase(
        input=query,
        actual_output=actual_output or "(retrieval-only; no LLM answer)",
        expected_output=expected_output,
        retrieval_context=list(retrieval_contexts),
    )
    out: Dict[str, Any] = {}
    rel = ContextualRelevancyMetric(threshold=relevancy_threshold)
    rel.measure(tc)
    out["contextual_relevancy"] = {
        "score": rel.score,
        "reason": getattr(rel, "reason", None),
        "success": getattr(rel, "success", None),
    }
    if include_precision_recall and expected_output:
        prec = ContextualPrecisionMetric(threshold=relevancy_threshold)
        rec = ContextualRecallMetric(threshold=relevancy_threshold)
        prec.measure(tc)
        rec.measure(tc)
        out["contextual_precision"] = {"score": prec.score, "reason": getattr(prec, "reason", None)}
        out["contextual_recall"] = {"score": rec.score, "reason": getattr(rec, "reason", None)}
    return out
