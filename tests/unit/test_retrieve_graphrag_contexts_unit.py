"""Unit: retrieve_graphrag_contexts (Y grafo-anclado, sin Neo4j).

Verifica el ensamblaje del contexto grafo-anclado a partir de un ``search`` fake:
top-k por texto + entidades/relaciones del grafo, verbalización, dedupe,
degradación a solo-texto y propagación de parámetros (limit, min_confidence).
"""

from __future__ import annotations

import pytest

from ungraph.domain.services.search_service import SearchResult
from ungraph.evaluation.retrieval_context_eval import retrieve_graphrag_contexts

pytestmark = pytest.mark.unit


class FakeSearch:
    """SearchService fake: text_search canned + fetch_graph_context_for_chunks opcional."""

    def __init__(self, hits, graph=None, with_graph=True):
        self._hits = hits
        self._graph = graph or {}
        self._with_graph = with_graph
        self.last_limit = None
        self.last_fetch = None

    def text_search(self, query_text, limit=5):
        self.last_limit = limit
        return list(self._hits[:limit])

    # Solo se expone si with_graph=True (para probar degradación a solo-texto).
    def __getattr__(self, name):
        if name == "fetch_graph_context_for_chunks" and self.__dict__.get(
            "_with_graph"
        ):

            def _fetch(chunk_ids, *, min_confidence=0.0):
                self.last_fetch = {
                    "chunk_ids": list(chunk_ids),
                    "min_confidence": min_confidence,
                }
                return {
                    cid: self._graph[cid] for cid in chunk_ids if cid in self._graph
                }

            return _fetch
        raise AttributeError(name)


def _hit(chunk_id, content, score=1.0):
    return SearchResult(
        content=content, score=score, chunk_id=chunk_id, chunk_id_consecutive=0
    )


def test_graph_context_includes_text_entities_and_relations():
    hits = [_hit("c1", "Steve Jobs and Apple.")]
    graph = {
        "c1": {
            "entities": [
                {"name": "Steve Jobs", "type": "PERSON", "confidence": 1.0},
                {"name": "Apple Inc.", "type": "ORG", "confidence": 1.0},
            ],
            "relations": [
                {
                    "subject": "Steve Jobs",
                    "predicate": "FOUNDED",
                    "object": "Apple Inc.",
                },
            ],
        }
    }
    search = FakeSearch(hits, graph)

    ctxs = retrieve_graphrag_contexts(search, "who founded apple", top_k=5)

    assert len(ctxs) == 1
    ctx = ctxs[0]
    assert "Steve Jobs and Apple." in ctx  # texto del chunk
    assert "Steve Jobs (PERSON)" in ctx
    assert "Apple Inc. (ORG)" in ctx
    assert "Steve Jobs FOUNDED Apple Inc." in ctx  # relación tipada (discrimina llm)


def test_forwards_limit_and_min_confidence():
    hits = [_hit("c1", "x"), _hit("c2", "y")]
    search = FakeSearch(hits, {"c1": {"entities": [], "relations": []}})

    retrieve_graphrag_contexts(search, "q", top_k=2, min_confidence=0.5)

    assert search.last_limit == 2
    assert search.last_fetch == {"chunk_ids": ["c1", "c2"], "min_confidence": 0.5}


def test_dedupe_and_skip_empty_entity_names():
    hits = [_hit("c1", "text")]
    graph = {
        "c1": {
            "entities": [
                {"name": "Apple", "type": "ORG"},
                {"name": "apple", "type": "ORG"},  # duplicado case-insensitive
                {"name": "", "type": "ORG"},  # vacío → se descarta
                {"name": "Bare", "type": "UNKNOWN"},  # UNKNOWN → sin sufijo de tipo
            ],
            "relations": [],
        }
    }
    ctxs = retrieve_graphrag_contexts(FakeSearch(hits, graph), "q")

    ent_line = [ln for ln in ctxs[0].splitlines() if ln.startswith("[graph entities]")][
        0
    ]
    assert ent_line.count("Apple") == 1  # dedupe
    assert "Bare" in ent_line and "Bare (UNKNOWN)" not in ent_line


def test_no_hits_returns_empty():
    assert retrieve_graphrag_contexts(FakeSearch([], {}), "q") == []


def test_degrades_to_text_only_without_graph_method():
    hits = [_hit("c1", "only text here")]
    search = FakeSearch(hits, {}, with_graph=False)

    ctxs = retrieve_graphrag_contexts(search, "q")

    assert ctxs == ["only text here"]


def test_exclude_chunk_text_keeps_only_graph_block():
    hits = [_hit("c1", "chunk body")]
    graph = {"c1": {"entities": [{"name": "X", "type": "ORG"}], "relations": []}}
    ctxs = retrieve_graphrag_contexts(
        FakeSearch(hits, graph), "q", include_chunk_text=False
    )

    assert "chunk body" not in ctxs[0]
    assert "X (ORG)" in ctxs[0]
