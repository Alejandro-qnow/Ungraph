"""Guards for GraphRAG Cypher builders.

Labels and property names are interpolated into the query. Values must stay
in parameters. Relationship types use a stricter pattern than node labels
(all caps), so a mutant that reuses the label regex is rejected.
"""

from __future__ import annotations

import pytest

from ungraph.infrastructure.services.graphrag_search_patterns import (
    GraphRAGSearchPatterns,
)

pytestmark = pytest.mark.unit

INJECTION = "test' OR '1'='1"


class TestMetadataFiltering:
    @pytest.mark.parametrize(
        "key", ["123invalid", "with-dash", "with space", "file.name"]
    )
    def test_rejects_property_names_that_cannot_be_identifiers(self, key: str) -> None:
        with pytest.raises(ValueError, match=f"Invalid property name: {key}"):
            GraphRAGSearchPatterns.metadata_filtering("q", {key: "v"})

    def test_keeps_filter_values_and_query_text_out_of_the_cypher_string(self) -> None:
        query, params = GraphRAGSearchPatterns.metadata_filtering(
            INJECTION,
            {"filename": "notes.md", "page_number": 2},
            limit=4,
        )
        assert "node.filename = $filename" in query
        assert "node.page_number = $page_number" in query
        assert "$query_text" in query
        assert INJECTION not in query
        assert "notes.md" not in query
        assert params == {
            "query_text": INJECTION,
            "limit": 4,
            "filename": "notes.md",
            "page_number": 2,
        }


class TestParentChildRetriever:
    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"parent_label": "page"}, "Invalid parent_label: page"),
            ({"child_label": "chunk-1"}, "Invalid child_label: chunk-1"),
            ({"relationship_type": "HasChunk"}, "Invalid relationship_type: HasChunk"),
            (
                {"relationship_type": "has_chunk"},
                "Invalid relationship_type: has_chunk",
            ),
        ],
    )
    def test_rejects_labels_that_would_break_or_loosen_the_identifier_rule(
        self, kwargs: dict, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            GraphRAGSearchPatterns.parent_child_retriever("q", **kwargs)

    def test_interpolates_only_validated_identifiers(self) -> None:
        query, params = GraphRAGSearchPatterns.parent_child_retriever(
            INJECTION,
            parent_label="Page",
            child_label="Chunk",
            relationship_type="HAS_CHUNK",
            limit=3,
        )
        assert "(parent_node:Page)-[:HAS_CHUNK]->(child_node:Chunk)" in query
        assert "$query_text" in query
        assert INJECTION not in query
        assert params == {"query_text": INJECTION, "limit": 3}


class TestBasicRetriever:
    def test_binds_query_and_limit(self) -> None:
        query, params = GraphRAGSearchPatterns.basic_retriever(INJECTION, limit=0)
        assert (
            'CALL db.index.fulltext.queryNodes("chunk_content", $query_text)' in query
        )
        assert "LIMIT $limit" in query
        assert INJECTION not in query
        assert params == {"query_text": INJECTION, "limit": 0}
