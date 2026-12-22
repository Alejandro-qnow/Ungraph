"""Unit: registro de patrones de grafo (``predefined_patterns.py``)."""

from __future__ import annotations

import pytest

from ungraph.domain.value_objects.graph_pattern import GraphPattern
from ungraph.domain.value_objects.predefined_patterns import (
    DOMAIN_GRAPH_PATTERN,
    EPISODIC_MEMORY_GRAPH_PATTERN,
    FILE_PAGE_CHUNK_PATTERN,
    GRAPHRAG_ENTITY_COMMUNITY_PATTERN,
    HYPOTHETICAL_QUESTIONS_PATTERN,
    LEXICAL_GRAPH_EXTRACTED_ENTITIES_PATTERN,
    PATTERN_REGISTRY,
    PROCEDURAL_MEMORY_GRAPH_PATTERN,
    SEMANTIC_MEMORY_GRAPH_PATTERN,
    TEMPORAL_MEMORY_GRAPH_PATTERN,
    TEXT_SEQUENCE_PATTERN,
    resolve_graph_pattern,
)

pytestmark = pytest.mark.unit

ALL_PATTERNS = [
    FILE_PAGE_CHUNK_PATTERN,
    GRAPHRAG_ENTITY_COMMUNITY_PATTERN,
    LEXICAL_GRAPH_EXTRACTED_ENTITIES_PATTERN,
    TEXT_SEQUENCE_PATTERN,
    DOMAIN_GRAPH_PATTERN,
    EPISODIC_MEMORY_GRAPH_PATTERN,
    SEMANTIC_MEMORY_GRAPH_PATTERN,
    PROCEDURAL_MEMORY_GRAPH_PATTERN,
    TEMPORAL_MEMORY_GRAPH_PATTERN,
    HYPOTHETICAL_QUESTIONS_PATTERN,
]

NON_INGESTABLE_PATTERNS = [p for p in ALL_PATTERNS if p.name != "FILE_PAGE_CHUNK"]


def test_file_page_chunk_is_ingestable_by_default():
    assert FILE_PAGE_CHUNK_PATTERN.ingestable is True


def test_graphrag_entity_community_is_not_ingestable():
    assert GRAPHRAG_ENTITY_COMMUNITY_PATTERN.ingestable is False


def test_graphrag_entity_community_validates_without_exception():
    # __post_init__ ya corrió al definir el módulo; esto confirma que las
    # relaciones referencian nodos declarados en el mismo patrón.
    node_labels = {n.label for n in GRAPHRAG_ENTITY_COMMUNITY_PATTERN.node_definitions}
    for rel in GRAPHRAG_ENTITY_COMMUNITY_PATTERN.relationship_definitions:
        assert rel.from_node in node_labels
        assert rel.to_node in node_labels


def test_registry_contains_all_ten_patterns():
    assert set(PATTERN_REGISTRY) == {
        "FILE_PAGE_CHUNK",
        "GRAPHRAG_ENTITY_COMMUNITY",
        "LEXICAL_GRAPH_EXTRACTED_ENTITIES",
        "TEXT_SEQUENCE",
        "DOMAIN_GRAPH",
        "EPISODIC_MEMORY_GRAPH",
        "SEMANTIC_MEMORY_GRAPH",
        "PROCEDURAL_MEMORY_GRAPH",
        "TEMPORAL_MEMORY_GRAPH",
        "HYPOTHETICAL_QUESTIONS",
    }


@pytest.mark.parametrize("pattern", ALL_PATTERNS, ids=lambda p: p.name)
def test_every_pattern_is_a_valid_graph_pattern(pattern):
    assert isinstance(pattern, GraphPattern)
    node_labels = {n.label for n in pattern.node_definitions}
    for rel in pattern.relationship_definitions:
        assert rel.from_node in node_labels
        assert rel.to_node in node_labels


@pytest.mark.parametrize("pattern", NON_INGESTABLE_PATTERNS, ids=lambda p: p.name)
def test_overlay_patterns_are_not_ingestable(pattern):
    assert pattern.ingestable is False


def test_resolve_graph_pattern_by_name():
    assert resolve_graph_pattern("FILE_PAGE_CHUNK") is FILE_PAGE_CHUNK_PATTERN


def test_resolve_graph_pattern_passthrough():
    assert (
        resolve_graph_pattern(GRAPHRAG_ENTITY_COMMUNITY_PATTERN)
        is GRAPHRAG_ENTITY_COMMUNITY_PATTERN
    )


def test_resolve_graph_pattern_unknown_name_raises_with_options():
    with pytest.raises(KeyError, match="FILE_PAGE_CHUNK"):
        resolve_graph_pattern("NOPE")
