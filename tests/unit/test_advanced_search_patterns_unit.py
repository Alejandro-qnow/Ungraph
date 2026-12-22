"""Unit: ``AdvancedSearchPatterns.hypothetical_question_retriever`` (query
builder puro -- igual que el resto de métodos del archivo, no ejecuta
contra Neo4j, solo construye ``(cypher, params)``)."""

from __future__ import annotations

import pytest

from ungraph.infrastructure.services.advanced_search_patterns import (
    AdvancedSearchPatterns,
)

pytestmark = pytest.mark.unit


def test_returns_cypher_and_params():
    query, params = AdvancedSearchPatterns.hypothetical_question_retriever(
        "what is X?", limit=3
    )
    assert params == {"query_text": "what is X?", "limit": 3}


def test_cypher_uses_question_fulltext_index():
    query, _ = AdvancedSearchPatterns.hypothetical_question_retriever("q")
    assert 'db.index.fulltext.queryNodes("question_text"' in query


def test_cypher_traverses_has_question_to_chunk():
    query, _ = AdvancedSearchPatterns.hypothetical_question_retriever("q")
    assert "(question:Question)-[:HAS_QUESTION]->(chunk:Chunk)" in query


def test_default_limit_is_five():
    _query, params = AdvancedSearchPatterns.hypothetical_question_retriever("q")
    assert params["limit"] == 5
