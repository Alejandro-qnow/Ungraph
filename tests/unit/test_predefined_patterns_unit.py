"""Unit: registro de patrones de grafo (``predefined_patterns.py``)."""

from __future__ import annotations

import pytest

from ungraph.domain.value_objects.predefined_patterns import (
    FILE_PAGE_CHUNK_PATTERN,
    GRAPHRAG_ENTITY_COMMUNITY_PATTERN,
    PATTERN_REGISTRY,
    resolve_graph_pattern,
)

pytestmark = pytest.mark.unit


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


def test_registry_contains_both_patterns():
    assert set(PATTERN_REGISTRY) == {"FILE_PAGE_CHUNK", "GRAPHRAG_ENTITY_COMMUNITY"}


def test_resolve_graph_pattern_by_name():
    assert resolve_graph_pattern("FILE_PAGE_CHUNK") is FILE_PAGE_CHUNK_PATTERN


def test_resolve_graph_pattern_passthrough():
    assert resolve_graph_pattern(GRAPHRAG_ENTITY_COMMUNITY_PATTERN) is GRAPHRAG_ENTITY_COMMUNITY_PATTERN


def test_resolve_graph_pattern_unknown_name_raises_with_options():
    with pytest.raises(KeyError, match="FILE_PAGE_CHUNK"):
        resolve_graph_pattern("NOPE")
