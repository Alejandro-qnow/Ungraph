"""Contract tests for graph-pattern value objects and Cypher generation.

Replaces the uncollected copies that imported ``domain.*`` / ``src.*``
(``test_graph_patterns.py``, ``test_predefined_patterns.py``, ``test_unit_complete.py``).
Assertions name the rejected value and the exact guard so a loosened regex,
a dropped check, or a swapped edge direction fails.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from ungraph.domain.value_objects.graph_pattern import (
    GraphPattern,
    NodeDefinition,
    RelationshipDefinition,
)
from ungraph.domain.value_objects.predefined_patterns import FILE_PAGE_CHUNK_PATTERN
from ungraph.infrastructure.services.neo4j_pattern_service import Neo4jPatternService

pytestmark = pytest.mark.unit


def _node(label: str = "File") -> NodeDefinition:
    return NodeDefinition(label=label, required_properties={"id": str})


def _pattern(
    *rels: RelationshipDefinition, nodes: list[NodeDefinition] | None = None
) -> GraphPattern:
    return GraphPattern(
        name="Sample",
        description="Sample pattern",
        node_definitions=nodes or [_node("File"), _node("Page")],
        relationship_definitions=list(rels),
    )


class TestNodeDefinition:
    def test_accepts_pascal_and_upper_labels_and_optional_index(self) -> None:
        pascal = NodeDefinition(
            label="File2",
            required_properties={"filename": str},
            optional_properties={"created_at": int},
            indexes=["created_at"],
        )
        upper = NodeDefinition(label="VALID_LABEL", required_properties={"id": str})

        assert pascal.label == "File2"
        assert pascal.indexes == ["created_at"]
        assert upper.label == "VALID_LABEL"

    @pytest.mark.parametrize(
        "label",
        ["", "file", "file-name", "123File", "with space"],
    )
    def test_rejects_bad_label(self, label: str) -> None:
        with pytest.raises(ValueError, match="Invalid label format|cannot be empty"):
            NodeDefinition(label=label, required_properties={"id": str})

    def test_empty_label_names_the_guard(self) -> None:
        with pytest.raises(ValueError, match="Node label cannot be empty"):
            NodeDefinition(label="")

    @pytest.mark.parametrize("prop", ["file-name", "123invalid", "with space"])
    def test_rejects_bad_property_on_required_and_optional(self, prop: str) -> None:
        with pytest.raises(ValueError, match=f"Invalid property name: {prop}"):
            NodeDefinition(label="File", required_properties={prop: str})
        with pytest.raises(ValueError, match=f"Invalid property name: {prop}"):
            NodeDefinition(label="File", optional_properties={prop: str})

    def test_rejects_index_missing_from_both_property_maps(self) -> None:
        with pytest.raises(ValueError, match="Index property 'missing' not found"):
            NodeDefinition(
                label="File",
                required_properties={"filename": str},
                optional_properties={"created_at": int},
                indexes=["missing"],
            )

    def test_is_frozen(self) -> None:
        node = _node()
        with pytest.raises(FrozenInstanceError):
            node.label = "Page"


class TestRelationshipDefinition:
    def test_accepts_outgoing_and_incoming(self) -> None:
        outgoing = RelationshipDefinition(
            from_node="File",
            to_node="Page",
            relationship_type="CONTAINS",
        )
        incoming = RelationshipDefinition(
            from_node="File",
            to_node="Page",
            relationship_type="Contains",
            direction="INCOMING",
        )
        assert outgoing.direction == "OUTGOING"
        assert incoming.direction == "INCOMING"
        assert incoming.relationship_type == "Contains"

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            (
                {"from_node": "", "to_node": "Page", "relationship_type": "CONTAINS"},
                "from_node cannot be empty",
            ),
            (
                {"from_node": "File", "to_node": "", "relationship_type": "CONTAINS"},
                "to_node cannot be empty",
            ),
            (
                {"from_node": "File", "to_node": "Page", "relationship_type": ""},
                "relationship_type cannot be empty",
            ),
        ],
    )
    def test_rejects_empty_endpoints(self, kwargs: dict, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            RelationshipDefinition(**kwargs)

    @pytest.mark.parametrize("rel_type", ["contains", "with-dash", "with space"])
    def test_rejects_bad_type(self, rel_type: str) -> None:
        with pytest.raises(ValueError, match="Invalid relationship_type format"):
            RelationshipDefinition(
                from_node="File", to_node="Page", relationship_type=rel_type
            )

    def test_rejects_direction_outside_the_two_allowed_values(self) -> None:
        with pytest.raises(ValueError, match="Invalid direction: BIDIRECTIONAL"):
            RelationshipDefinition(
                from_node="File",
                to_node="Page",
                relationship_type="CONTAINS",
                direction="BIDIRECTIONAL",
            )

    def test_rejects_bad_relationship_property(self) -> None:
        with pytest.raises(
            ValueError, match="Invalid relationship property name: 123weight"
        ):
            RelationshipDefinition(
                from_node="File",
                to_node="Page",
                relationship_type="CONTAINS",
                properties={"123weight": int},
            )


class TestGraphPattern:
    def test_rejects_empty_name_and_description_separately(self) -> None:
        node = _node()
        with pytest.raises(ValueError, match="Pattern name cannot be empty"):
            GraphPattern(
                name="",
                description="ok",
                node_definitions=[node],
                relationship_definitions=[],
            )
        with pytest.raises(ValueError, match="Pattern description cannot be empty"):
            GraphPattern(
                name="OK",
                description="",
                node_definitions=[node],
                relationship_definitions=[],
            )

    def test_rejects_zero_nodes(self) -> None:
        with pytest.raises(ValueError, match="at least one node definition"):
            GraphPattern(
                name="EMPTY",
                description="none",
                node_definitions=[],
                relationship_definitions=[],
            )

    def test_rejects_unknown_from_and_to_by_name(self) -> None:
        nodes = [_node("File")]
        with pytest.raises(ValueError, match="unknown node 'Ghost'"):
            _pattern(
                RelationshipDefinition(
                    from_node="Ghost", to_node="File", relationship_type="CONTAINS"
                ),
                nodes=nodes,
            )
        with pytest.raises(ValueError, match="unknown node 'Ghost'"):
            _pattern(
                RelationshipDefinition(
                    from_node="File", to_node="Ghost", relationship_type="CONTAINS"
                ),
                nodes=nodes,
            )

    def test_is_frozen(self) -> None:
        pattern = _pattern()
        with pytest.raises(FrozenInstanceError):
            pattern.name = "Other"


class TestFilePageChunkPattern:
    def test_catalog_matches_the_ingest_topology(self) -> None:
        pattern = FILE_PAGE_CHUNK_PATTERN
        labels = {node.label for node in pattern.node_definitions}
        rels = {
            (rel.from_node, rel.relationship_type, rel.to_node, rel.direction)
            for rel in pattern.relationship_definitions
        }
        chunk = next(node for node in pattern.node_definitions if node.label == "Chunk")

        assert pattern.name == "FILE_PAGE_CHUNK"
        assert labels == {"File", "Page", "Chunk"}
        assert rels == {
            ("File", "CONTAINS", "Page", "OUTGOING"),
            ("Page", "HAS_CHUNK", "Chunk", "OUTGOING"),
            ("Chunk", "NEXT_CHUNK", "Chunk", "OUTGOING"),
        }
        assert set(chunk.required_properties) == {
            "chunk_id",
            "page_content",
            "embeddings",
            "embeddings_dimensions",
        }
        assert "source_document_uid" in chunk.optional_properties
        assert "source_document_uid" in chunk.indexes
        assert pattern.search_patterns == ["basic", "hybrid"]


class TestNeo4jPatternServiceCypher:
    def test_create_keeps_values_as_parameters_and_honors_incoming(self) -> None:
        pattern = GraphPattern(
            name="INCOMING_EDGE",
            description="Page points at Chunk",
            node_definitions=[
                NodeDefinition(
                    label="Page",
                    required_properties={"page_number": int},
                    optional_properties={"note": str},
                ),
                NodeDefinition(label="Chunk", required_properties={"chunk_id": str}),
            ],
            relationship_definitions=[
                RelationshipDefinition(
                    from_node="Page",
                    to_node="Chunk",
                    relationship_type="HAS_CHUNK",
                    direction="INCOMING",
                    properties={"weight": float},
                )
            ],
        )
        cypher = Neo4jPatternService().generate_cypher(pattern, "create")

        assert "MERGE (n0:Page {page_number: $page_number})" in cypher
        assert "ON CREATE SET n0.note = $note" in cypher
        assert "MERGE (n1:Chunk {chunk_id: $chunk_id})" in cypher
        assert "MERGE (n0)<-[:HAS_CHUNK {weight: $weight}]-(n1)" in cypher
        assert "MERGE (n0)-[:HAS_CHUNK" not in cypher

    def test_unknown_operation_names_itself(self) -> None:
        with pytest.raises(ValueError, match="Operation 'drop' not yet implemented"):
            Neo4jPatternService().generate_cypher(FILE_PAGE_CHUNK_PATTERN, "drop")

    def test_validate_pattern_rejects_a_bypassed_empty_name(self) -> None:
        pattern = replace(FILE_PAGE_CHUNK_PATTERN)
        object.__setattr__(pattern, "name", "")
        assert Neo4jPatternService().validate_pattern(pattern) is False

    def test_validate_pattern_accepts_the_catalog_pattern(self) -> None:
        assert Neo4jPatternService().validate_pattern(FILE_PAGE_CHUNK_PATTERN) is True
